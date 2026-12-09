#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scraper del listado COMPLETO de YetiPelis (yetipelis.com) para BenitoTv.

Qué hace:
  - Recorre /movies (834 págs) y /series (231 págs): título, año, rating,
    póster, duración/temporadas, sinopsis y URL de la página.
  - Recorre todas las páginas de /genre/<slug> para asignar géneros
    (las tarjetas del listado NO traen géneros).
  - Cruza con el catalogo.json actual (CineFlix, 8.398 títulos, con IDs
    de TMDB) para pegar el TMDB id a cada título que coincida por
    título+año+tipo, y para completar el backdrop (TMDB w780).
  - Guarda todo en catalogo-yetipelis.json (se actualiza página a página
    y se puede reanudar: las páginas ya descargadas se saltan).

El listado NO expone el TMDB id en las tarjetas: el id queda como el
TMDB id cuando el cruce lo encuentra, y como la URL de la página de
YetiPelis en caso contrario (el resolvedor puede sacar el TMDB id de
la página del título con su data-pass en el momento de reproducir).

NO descarga videos, no abre fichas de video, no usa cuentas.
Las páginas de YetiPelis cargan sin reto de Cloudflare (verificado).
Adaptado para CI (BenitoTv v1.5): las rutas son relativas a la raíz del
repo (el script vive en scripts/, la raíz es su directorio padre) y se
pueden sobreescribir con variables de entorno. Comportamiento idéntico
al original: mismos parsers, mismo dedup, mismo estado de reanudación.

  BENITOTV_ROOT   raíz del repo (por defecto: padre de scripts/)
  YETIPELIS_OUT   salida del scrape (por defecto: <root>/catalogo-yetipelis.json)
  YETIPELIS_STATE estado de reanudación (por defecto: <root>/_scrape_state.json)
  YETIPELIS_OLD   catálogo viejo para el cruce TMDB
                  (por defecto: <root>/catalogo.json, que tras la primera
                  ejecución en CI ya ES el catálogo fusionado)

Uso:
  python3 scripts/scrape_yetipelis.py [LIMITE]
  LIMITE = nº de páginas por listado (0 o ausente = completo).
  El job diario pasa 5 (los listados van de newest-first, así la
  página 1 —que se re-descarga siempre— trae los títulos nuevos).
"""

import json
import os
import re
import sys
import time
import unicodedata
from html import unescape

import requests

BASE = "https://yetipelis.com"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
OUT = os.environ.get("YETIPELIS_OUT") or os.path.join(ROOT, "catalogo-yetipelis.json")
STATE = os.environ.get("YETIPELIS_STATE") or os.path.join(ROOT, "_scrape_state.json")
OLD = os.environ.get("YETIPELIS_OLD") or os.path.join(ROOT, "catalogo.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    "Referer": BASE + "/",
}

DELAY = 0.6          # segundos entre peticiones
TIMEOUT = 10         # segundos por petición (fallar rápido; los fallos
MAX_RETRIES = 1      # se reintentan al final y al reanudar, no aquí)

# slug -> nombre en español (verificado: las 27 existen, todas 200)
GENRES = {
    "accion": "Acción",
    "accion-y-aventura": "Acción y aventura",
    "animacion": "Animación",
    "aventura": "Aventura",
    "belica": "Bélica",
    "belica-y-politica": "Bélica y política",
    "ciencia-ficcion": "Ciencia ficción",
    "ciencia-ficcion-y-fantasia": "Ciencia ficción y fantasía",
    "comedia": "Comedia",
    "crimen": "Crimen",
    "documental": "Documental",
    "drama": "Drama",
    "familia": "Familia",
    "fantasia": "Fantasía",
    "historia": "Historia",
    "infantil": "Infantil",
    "misterio": "Misterio",
    "musica": "Música",
    "pelicula-de-tv": "Película de TV",
    "reality": "Reality",
    "romance": "Romance",
    "suspense": "Suspense",
    "talk-show": "Talk show",
    "telenovela": "Telenovela",
    "terror": "Terror",
    "western": "Western",
}

CARD_RE = re.compile(r'<a class="yc" href="([^"]+)">(.*?)</a>', re.S)
IMG_RE = re.compile(r'<img[^>]+src="(https://yetipelis\.com/content/uploads/[^"]+)"')
RATING_RE = re.compile(r'<b class="yc-r">([^<]*)</b>')
TITLE_RE = re.compile(r'<span class="yc-t">([^<]+)</span>')
META_RE = re.compile(
    r'<span class="yc-m"><span>([^<]*)</span>\s*<span>([^<]*)</span></span>')
SYN_RE = re.compile(r'<span class="yc-o">([^<]*)</span>')
PAGER_RE = re.compile(r'<nav class="pager".*?</nav>', re.S)
PAGE_NUM_RE = re.compile(r'/page/(\d+)')
GENRE_LINK_RE = re.compile(r'href="/genre/([a-z0-9-]+)"[^>]*>([^<]{1,40})<')


def parse_cards(html):
    """Extrae las tarjetas de una página de listado."""
    out = []
    for m in CARD_RE.finditer(html):
        href, body = m.group(1), m.group(2)
        if href.startswith("/movie/"):
            tipo = "pelicula"
        elif href.startswith("/series/"):
            tipo = "serie"
        else:
            continue
        img = IMG_RE.search(body)
        rating = RATING_RE.search(body)
        title = TITLE_RE.search(body)
        meta = META_RE.search(body)
        syn = SYN_RE.search(body)
        if not title:
            continue
        anio = meta.group(1).strip() if meta else ""
        dur = meta.group(2).strip() if meta else ""
        out.append({
            "url": BASE + href,
            "tipo": tipo,
            "titulo": unescape(title.group(1).strip()),
            "anio": anio,
            "rating": rating.group(1).strip() if rating else "",
            "poster": img.group(1) if img else "",
            "duracion": unescape(dur),
            "sinopsis": (unescape(syn.group(1).strip()).rstrip("…") if syn else ""),
        })
    return out


def max_page(html):
    """Última página según el pager de la página 1 (None si no hay)."""
    m = PAGER_RE.search(html)
    if not m:
        return None
    nums = [int(x) for x in PAGE_NUM_RE.findall(m.group(0))]
    return max(nums) if nums else None


def norm(s):
    """Normaliza un título para comparar: minúsculas, sin acentos ni signos."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


ARTICLES = ("the ", "a ", "an ", "el ", "la ", "los ", "las ", "un ", "una ")


def norm_key(titulo, anio, tipo):
    n = norm(titulo)
    for a in ARTICLES:
        if n.startswith(a):
            n = n[len(a):]
            break
    return (n, str(anio).strip(), tipo)


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0  # smoke test: N págs por listado
    session = requests.Session()
    session.headers.update(HEADERS)

    # --- estado para reanudar ---
    state = {"fetched": [], "failed": []}
    if os.path.exists(STATE):
        try:
            state = json.load(open(STATE, encoding="utf-8"))
        except Exception:
            pass
    fetched = set(state.get("fetched", []))
    failed = list(state.get("failed", []))

    catalogo = {}  # url -> entrada
    if os.path.exists(OUT):
        try:
            for c in json.load(open(OUT, encoding="utf-8")):
                catalogo[c["url"]] = c
            print("Reanudando: %d títulos ya guardados" % len(catalogo))
        except Exception:
            pass

    def save_state():
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump({"fetched": sorted(fetched), "failed": failed},
                      f, ensure_ascii=False, indent=1)

    def save_catalog():
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(
                sorted(catalogo.values(),
                       key=lambda c: (c["tipo"], c["titulo"])),
                f, ensure_ascii=False, indent=1)

    def fetch(url):
        for intento in range(1, MAX_RETRIES + 1):
            try:
                resp = session.get(url, timeout=TIMEOUT)
                if resp.status_code == 200:
                    return resp.text
                print("  [HTTP %s] %s intento %d/%d"
                      % (resp.status_code, url, intento, MAX_RETRIES))
            except Exception as e:
                print("  [error: %s] %s intento %d/%d"
                      % (e, url, intento, MAX_RETRIES))
            time.sleep(DELAY * intento)
        return None

    def walk_listing(base_url, label, genre_name=None):
        """Recorre un listado paginado. Si genre_name, solo asigna género."""
        nonlocal catalogo
        page1 = fetch(base_url)
        if page1 is None:
            failed.append(base_url)
            print("  X %s: no cargó la página 1" % label)
            return 0
        last = max_page(page1)
        if last is None:
            last = 1
        if limit:
            last = min(last, limit)
        total_new = 0
        for page in range(1, last + 1):
            url = base_url if page == 1 else "%s/page/%d" % (base_url, page)
            if url in fetched and page != 1:
                continue
            html = page1 if page == 1 else fetch(url)
            if html is None:
                failed.append(url)
                print("  X %s p.%d: falló" % (label, page))
                continue
            cards = parse_cards(html)
            if not cards:
                print("  (p.%d vacía, fin de %s)" % (page, label))
                fetched.add(url)
                break
            for c in cards:
                if genre_name:
                    e = catalogo.get(c["url"])
                    if e is not None:
                        g = e.setdefault("generos", [])
                        if genre_name not in g:
                            g.append(genre_name)
                    # si el título no está en el catálogo base, se ignora
                    # (el género no crea entradas: evita duplicar por género)
                else:
                    if c["url"] not in catalogo:
                        catalogo[c["url"]] = {
                            "id": "",
                            "tipo": c["tipo"],
                            "titulo": c["titulo"],
                            "anio": c["anio"],
                            "rating": c["rating"],
                            "generos": [],
                            "poster": c["poster"],
                            "backdrop": "",
                            "url": c["url"],
                            "watch": c["url"],
                            "duracion": c["duracion"],
                            "sinopsis": c["sinopsis"],
                            "tmdb": "",
                        }
                        total_new += 1
                    else:
                        e = catalogo[c["url"]]
                        for k in ("rating", "poster", "duracion", "sinopsis"):
                            if not e.get(k) and c.get(k):
                                e[k] = c[k]
            fetched.add(url)
            save_catalog()
            save_state()
            if page % 50 == 0 or page == last:
                print("  %s p.%d/%d: total %d"
                      % (label, page, last, len(catalogo)))
            time.sleep(DELAY)
        print("  OK %s: %d páginas, total %d títulos"
              % (label, last, len(catalogo)))
        return total_new

    print("== Scraper listado completo de YetiPelis ==")
    print("Base: /movies + /series; luego géneros; al final cruce TMDB.")
    print()

    # --- 0. descubrir géneros en la home (por si hay más que los 27) ---
    home = fetch(BASE + "/")
    if home:
        for slug, name in GENRE_LINK_RE.findall(home):
            if slug not in GENRES and name.strip() and "Ver todo" not in name:
                GENRES[slug] = name.strip()
    print("Géneros a recorrer: %d" % len(GENRES))

    # --- 1. base: películas y series ---
    print("[1] Películas...")
    walk_listing(BASE + "/movies", "películas")
    print("[2] Series...")
    walk_listing(BASE + "/series", "series")

    # --- 2. géneros (solo asignan género a títulos ya conocidos) ---
    print("[3] Géneros (%d)..." % len(GENRES))
    for i, (slug, name) in enumerate(sorted(GENRES.items()), start=1):
        print("  género %d/%d: %s" % (i, len(GENRES), name))
        walk_listing(BASE + "/genre/" + slug, "género " + name, genre_name=name)

    # --- 3. reintento de fallidas ---
    if failed:
        print("[4] Reintentando %d páginas fallidas..." % len(failed))
        pendientes = [u for u in failed if u not in fetched]
        failed = []
        for url in pendientes:
            html = fetch(url)
            if html is None:
                failed.append(url)
                continue
            fetched.add(url)
            for c in parse_cards(html):
                if c["url"] not in catalogo:
                    catalogo[c["url"]] = {
                        "id": "", "tipo": c["tipo"], "titulo": c["titulo"],
                        "anio": c["anio"], "rating": c["rating"],
                        "generos": [], "poster": c["poster"], "backdrop": "",
                        "url": c["url"], "watch": c["url"],
                        "duracion": c["duracion"], "sinopsis": c["sinopsis"],
                        "tmdb": "",
                    }
            save_catalog()
            save_state()
            time.sleep(DELAY)
        print("  Quedaron fallidas: %d" % len(failed))

    # --- 4. cruce con el catálogo actual para TMDB id + backdrop ---
    print("[5] Cruce con catalogo.json (TMDB id + backdrop)...")
    old_by_key = {}
    try:
        old = json.load(open(OLD, encoding="utf-8"))
        for c in old:
            old_by_key[norm_key(c.get("titulo", ""), c.get("anio", ""),
                                 c.get("tipo", ""))] = c
        print("  Catálogo viejo: %d títulos" % len(old))
    except Exception as e:
        print("  No se pudo leer el catálogo viejo: %s" % e)
        old = []

    matched = 0
    for e in catalogo.values():
        o = old_by_key.get(norm_key(e["titulo"], e["anio"], e["tipo"]))
        if o:
            e["tmdb"] = str(o.get("id", ""))
            e["id"] = e["tmdb"]
            if not e.get("backdrop") and o.get("backdrop"):
                e["backdrop"] = o["backdrop"]
            matched += 1
        else:
            e["id"] = e["url"]
    save_catalog()
    save_state()
    print("  Coincidencias TMDB: %d de %d (%.1f%%)"
          % (matched, len(catalogo),
             100.0 * matched / max(1, len(catalogo))))

    print()
    print("Listo. Total: %d títulos en catalogo-yetipelis.json" % len(catalogo))
    generos = sorted({g for c in catalogo.values() for g in c["generos"]})
    print("Géneros con títulos (%d): %s" % (len(generos), ", ".join(generos)))
    if failed:
        print("Páginas fallidas al final (%d): %s" % (len(failed), failed[:10]))


if __name__ == "__main__":
    main()
