#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scraper del listado de CineFlix (cineflix.click) para BenitoTv
(v1.7.6, multi-fuente: YetiPelis + CineFlix).

Qué hace:
  - Recorre /peliculas y /series: título, año, rating, póster,
    backdrop, géneros y la URL de ver. Cada tarjeta trae el TMDB id
    en `data-id` ("movie:<tmdb>" / "tv:<tmdb>") y la página de ver en
    `data-watch` (películas: /ver/pelicula/<tmdb>; series:
    /ver/serie/<tmdb>/1/1), así que el TMDB id NO hay que cruzarlo:
    viene en el propio listado.
  - Guarda todo en catalogo-cineflix.json (se actualiza página a
    página y se puede reanudar: las páginas ya descargadas se saltan,
    salvo la página 1 que se re-descarga siempre porque los listados
    van de newest-first).

Las tarjetas del listado NO traen votos, solo la calificación
(`data-rating`); los votos llegan por TMDB/OMDb/Trakt como en el
resto del catálogo.

Robustez (CineFlix es más frágil que YetiPelis desde esta red):
  - La página /peliculas y /series a veces devuelven un reto de
    Cloudflare ("Just a moment...", 403) o respuestas chunked
    truncadas a través del proxy de salida; la home, /buscar, /ver/
    y la API no se ven afectadas. Por eso cada petición se reintenta
    con backoff exponencial, las páginas de reto se detectan y se
    tratan como fallo, y las fallidas se reintentan al final.
  - Si un listado falla por completo, el script NO borra el
    catalogo-cineflix.json anterior (el merge lo reutiliza) y sale
    con STATUS claro; el workflow valida el JSON y, si es inválido
    o vacío, sigue solo con YetiPelis.

NO descarga videos, no resuelve servidores, no usa cuentas.
Adaptado para CI (BenitoTv v1.7.6): las rutas son relativas a la
raíz del repo (el script vive en scripts/, la raíz es su directorio
padre) y se pueden sobreescribir con variables de entorno. Mismo
estilo que scrape_yetipelis.py: mismos parsers por regex, mismo
dedup, mismo estado de reanudación en _scrape_state.json (con
claves propias fetched_cineflix/failed_cineflix: NO se tocan las
claves de YetiPelis ni de los enriquecimientos).

  BENITOTV_ROOT     raíz del repo (por defecto: padre de scripts/)
  CINEFLIX_OUT      salida del scrape
                    (por defecto: <root>/catalogo-cineflix.json)
  CINEFLIX_STATE    estado de reanudación
                    (por defecto: <root>/_scrape_state.json)
  CINEFLIX_LISTINGS listados a recorrer, "url,tipo;url,tipo"
                    (por defecto: /peliculas,pelicula;/series,serie;
                    útil para probar con /buscar?q=... o si las
                    rutas de listado cambian)

Uso:
  python3 scripts/scrape_cineflix.py [LIMITE]
  LIMITE = nº de páginas por listado (0 o ausente = completo).
  El job diario pasa 5 (los listados van de newest-first, así la
  página 1 —que se re-descarga siempre— trae los títulos nuevos).
"""

import json
import os
import re
import sys
import time
from html import unescape

import requests

BASE = "https://cineflix.click"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
OUT = os.environ.get("CINEFLIX_OUT") or os.path.join(ROOT, "catalogo-cineflix.json")
STATE = os.environ.get("CINEFLIX_STATE") or os.path.join(ROOT, "_scrape_state.json")
LISTINGS = os.environ.get("CINEFLIX_LISTINGS") or (
    BASE + "/peliculas,pelicula;" + BASE + "/series,serie")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    "Referer": BASE + "/",
}

DELAY = 1.0          # segundos entre peticiones (educado: CineFlix
                     # es un sitio pequeño; YetiPelis usa 0.6)
TIMEOUT = 20         # segundos por petición
MAX_RETRIES = 5      # reintentos por página (el reto de Cloudflare y
                     # los cortes chunked son intermitentes: con 5
                     # intentos y backoff la mayoría se recupera)
MAX_PAGES = 500      # tope de seguridad por listado (si el paginador
                     # no se detecta y las páginas no se agotan)

# Tarjeta del listado (verificado en vivo en /buscar y en la home:
# el mismo markup lo usan /peliculas y /series):
#   <article class="card" data-id="movie:1233413"
#     data-title="Pecadores"
#     data-backdrop="https://image.tmdb.org/t/p/w780/....jpg"
#     data-url="https://cineflix.click/titulo/pelicula/1233413/pecadores"
#     data-watch="https://cineflix.click/ver/pelicula/1233413"
#     data-rating="7.5" data-meta="2026"
#     data-genres="Terror • Acción • Suspense" data-upcoming="0">
#     <a ...><div class="card__media">
#       <img ... src="https://image.tmdb.org/t/p/w342/....jpg">
CARD_RE = re.compile(r'<article class="card"([^>]*)>(.*?)</article>', re.S)
DATA_RE = re.compile(r'data-([a-z-]+)="([^"]*)"')
IMG_RE = re.compile(r'<img[^>]+src="(https://image\.tmdb\.org[^"]+)"')
PAGE_LINK_RE = re.compile(r'[?&]page=(\d+)')
YEAR_RE = re.compile(r'(\d{4})')
TMDB_ID_RE = re.compile(r'^(\d+)$')
WATCH_RE = re.compile(r'/ver/(pelicula|serie)/(\d+)')

# Géneros en inglés (TMDB) -> español. Las tarjetas mezclan ambos:
# "Terror • Acción • Suspense" (español) y "Sci-Fi & Fantasy • Drama"
# (inglés). Sin este mapa, las series en inglés quedarían con género
# en inglés y la app las agruparía aparte.
GENRE_ES = {
    "action": "Acción",
    "action & adventure": "Acción y aventura",
    "adventure": "Aventura",
    "animation": "Animación",
    "comedy": "Comedia",
    "crime": "Crimen",
    "documentary": "Documental",
    "drama": "Drama",
    "family": "Familia",
    "fantasy": "Fantasía",
    "history": "Historia",
    "horror": "Terror",
    "kids": "Infantil",
    "music": "Música",
    "mystery": "Misterio",
    "news": "Noticias",
    "reality": "Reality",
    "romance": "Romance",
    "sci-fi & fantasy": "Ciencia ficción y fantasía",
    "science fiction": "Ciencia ficción",
    "soap": "Telenovela",
    "talk": "Talk show",
    "thriller": "Suspense",
    "tv movie": "Película de TV",
    "war": "Bélica",
    "war & politics": "Bélica y política",
    "western": "Western",
}


def is_challenge(html):
    """True si la respuesta es la página de reto de Cloudflare
    (título "Just a moment..." + challenges.cloudflare.com) en vez
    del listado real."""
    if not html:
        return True
    return ("Just a moment" in html
            and "challenges.cloudflare.com" in html)


def fetch_page(session, url):
    """GET con reintentos y backoff. Devuelve el HTML o None.
    Un 403 de reto, un chunked truncado o un timeout cuentan como
    fallo y se reintentan; un 200 con página de reto también."""
    for intento in range(1, MAX_RETRIES + 1):
        try:
            resp = session.get(url, timeout=TIMEOUT)
            if resp.status_code == 200:
                if is_challenge(resp.text):
                    print("  [reto Cloudflare] %s intento %d/%d"
                          % (url, intento, MAX_RETRIES))
                else:
                    return resp.text
            else:
                print("  [HTTP %s] %s intento %d/%d"
                      % (resp.status_code, url, intento, MAX_RETRIES))
        except Exception as e:
            print("  [error: %s] %s intento %d/%d"
                  % (type(e).__name__, url, intento, MAX_RETRIES))
        time.sleep(DELAY * intento)
    return None


def norm_genres(raw):
    """data-genres: "Terror • Acción • Suspense" -> lista en español."""
    out = []
    for g in (raw or "").split("•"):
        g = unescape(g).strip()
        if not g:
            continue
        es = GENRE_ES.get(g.lower(), g)
        if es not in out:
            out.append(es)
    return out


def parse_cards(html):
    """Extrae las tarjetas de una página de listado."""
    out = []
    for m in CARD_RE.finditer(html):
        attrs, body = m.group(1), m.group(2)
        data = dict(DATA_RE.findall(attrs))
        data_id = data.get("id", "")
        tipo = None
        tmdb = ""
        if data_id.startswith("movie:"):
            tipo, tmdb = "pelicula", data_id[6:]
        elif data_id.startswith("tv:"):
            tipo, tmdb = "serie", data_id[3:]
        watch = data.get("watch", "")
        if not watch.startswith("http"):
            watch = BASE + watch if watch.startswith("/") else ""
        # Respaldo: el TMDB id y el tipo también están en la URL de ver.
        if not tmdb or not tipo:
            wm = WATCH_RE.search(watch)
            if wm:
                tipo = tipo or wm.group(1)
                tmdb = tmdb or wm.group(2)
        if not tmdb or not TMDB_ID_RE.match(tmdb):
            continue
        if not tipo:
            continue
        title = unescape(data.get("title", "")).strip()
        if not title:
            continue
        rating = data.get("rating", "").strip()
        if rating in ("", "—", "-"):
            rating = ""
        year = ""
        ym = YEAR_RE.search(data.get("meta", ""))
        if ym:
            year = ym.group(1)
        img = IMG_RE.search(body)
        backdrop = data.get("backdrop", "").strip()
        out.append({
            "id": tmdb,
            "tmdb": tmdb,
            "tipo": tipo,
            "titulo": title,
            "anio": year,
            "rating": rating,
            "generos": norm_genres(data.get("genres", "")),
            "poster": img.group(1) if img else "",
            "backdrop": backdrop,
            "url_cineflix": watch,
            "titulo_url": data.get("url", ""),
            "duracion": "",
            "sinopsis": "",
        })
    return out


def max_page(html):
    """Última página según los enlaces del paginador (?page=N).
    None si no hay paginador (se camina hasta agotar)."""
    nums = [int(x) for x in PAGE_LINK_RE.findall(html)]
    return max(nums) if nums else None


def page_url(base_url, page):
    """URL de la página N de un listado (respeta ? ya presente)."""
    if page == 1:
        return base_url
    sep = "&" if "?" in base_url else "?"
    return "%s%spage=%d" % (base_url, sep, page)


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    session = requests.Session()
    session.headers.update(HEADERS)

    # --- estado para reanudar (se conservan TODAS las claves: las
    # de YetiPelis y las de los enriquecimientos viven en el mismo
    # archivo; aquí solo se tocan fetched_cineflix/failed_cineflix) ---
    state = {}
    if os.path.exists(STATE):
        try:
            state = json.load(open(STATE, encoding="utf-8"))
        except Exception:
            state = {}
    fetched = set(state.get("fetched_cineflix", []))
    failed = list(state.get("failed_cineflix", []))

    catalogo = {}  # (tmdb, tipo) -> entrada
    if os.path.exists(OUT):
        try:
            for c in json.load(open(OUT, encoding="utf-8")):
                k = (str(c.get("tmdb") or c.get("id") or ""),
                     c.get("tipo") or "")
                if k[0]:
                    catalogo[k] = c
            print("Reanudando: %d títulos ya guardados" % len(catalogo))
        except Exception:
            pass

    def save_state():
        state["fetched_cineflix"] = sorted(fetched)
        state["failed_cineflix"] = failed
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)

    def save_catalog():
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(
                sorted(catalogo.values(),
                       key=lambda c: (c["tipo"], c["titulo"])),
                f, ensure_ascii=False, indent=1)

    def fetch(url):
        return fetch_page(session, url)

    def walk_listing(base_url, label):
        """Recorre un listado paginado. Devuelve (nuevos, ok). ok es
        False si ni la página 1 cargó (listado fallido)."""
        page1 = fetch(page_url(base_url, 1))
        if page1 is None:
            failed.append(page_url(base_url, 1))
            print("  X %s: no cargó la página 1" % label)
            return 0, False
        cards1 = parse_cards(page1)
        if not cards1:
            failed.append(page_url(base_url, 1))
            print("  X %s: página 1 sin tarjetas (¿cambió el markup?)"
                  % label)
            return 0, False
        last = max_page(page1)
        if last is None:
            last = MAX_PAGES
        if limit:
            last = min(last, limit)
        total_new = 0
        for page in range(1, last + 1):
            url = page_url(base_url, page)
            if url in fetched and page != 1:
                continue
            html = page1 if page == 1 else fetch(url)
            if html is None:
                failed.append(url)
                print("  X %s p.%d: falló" % (label, page))
                continue
            cards = parse_cards(html)
            new_here = 0
            for c in cards:
                k = (c["tmdb"], c["tipo"])
                if k not in catalogo:
                    catalogo[k] = c
                    new_here += 1
                else:
                    e = catalogo[k]
                    for f in ("rating", "poster", "backdrop",
                              "url_cineflix", "titulo_url"):
                        if not e.get(f) and c.get(f):
                            e[f] = c[f]
                    for g in c.get("generos", []):
                        if g not in e.setdefault("generos", []):
                            e["generos"].append(g)
            total_new += new_here
            fetched.add(url)
            save_catalog()
            save_state()
            if page % 10 == 0 or page == last:
                print("  %s p.%d/%s: total %d"
                      % (label, page,
                         last if last != MAX_PAGES else "?",
                         len(catalogo)))
            if page > 1 and new_here == 0 and not cards:
                print("  (p.%d vacía, fin de %s)" % (page, label))
                break
            if page > 1 and new_here == 0 and len(cards) > 0:
                # La página repite las tarjetas de la anterior (el
                # sitio ignora ?page=): no hay más que sacar.
                print("  (p.%d sin tarjetas nuevas, fin de %s)"
                      % (page, label))
                break
            time.sleep(DELAY)
        print("  OK %s: total %d títulos" % (label, len(catalogo)))
        return total_new, True

    print("== Scraper de CineFlix ==")
    print("Listados: /peliculas + /series (TMDB id en cada tarjeta).")
    print()

    # --- 0. visitar la home para coger cookies de sesión (best
    # effort: si falla, se sigue igual; las cookies ayudan a veces
    # con el reto de Cloudflare) ---
    try:
        home = fetch(BASE + "/")
        print("Home: %s" % ("200" if home else "falló (se sigue igual)"))
    except Exception:
        print("Home: falló (se sigue igual)")

    # --- 1. listados ---
    listings = []
    for part in LISTINGS.split(";"):
        part = part.strip()
        if not part:
            continue
        url, _, tipo = part.partition(",")
        listings.append((url.strip(), (tipo.strip() or url.strip())))
    ok_any = False
    for i, (url, label) in enumerate(listings, start=1):
        print("[%d] %s..." % (i, label))
        _new, ok = walk_listing(url, label)
        ok_any = ok_any or ok

    # --- 2. reintento de fallidas (una pasada) ---
    if failed:
        print("[%d] Reintentando %d páginas fallidas..."
              % (len(listings) + 1, len(failed)))
        pendientes = [u for u in failed if u not in fetched]
        failed = []
        for url in pendientes:
            html = fetch(url)
            if html is None:
                failed.append(url)
                continue
            fetched.add(url)
            for c in parse_cards(html):
                k = (c["tmdb"], c["tipo"])
                if k not in catalogo:
                    catalogo[k] = c
            save_catalog()
            save_state()
            time.sleep(DELAY)
        print("  Quedaron fallidas: %d" % len(failed))

    # No escribir un archivo vacío si no se descargó nada y no había
    # archivo previo: el workflow trata "sin archivo" igual que
    # "inválido" (sigue solo con YetiPelis), pero un [] vacío no
    # aporta nada y ensucia el repo.
    if catalogo or os.path.exists(OUT):
        save_catalog()
    save_state()
    print()
    print("Listo. Total: %d títulos en catalogo-cineflix.json"
          % len(catalogo))
    if failed:
        print("Páginas fallidas al final (%d): %s"
              % (len(failed), failed[:10]))
    if not ok_any:
        print("STATUS: FAILED — ningún listado cargó; se conserva el "
              "catalogo-cineflix.json anterior (si lo había) y el "
              "workflow seguirá solo con YetiPelis.")
    elif failed:
        print("STATUS: PARTIAL — algún listado o página falló; el "
              "catálogo es parcial y se reintentará mañana.")
    else:
        print("STATUS: OK")


if __name__ == "__main__":
    main()
