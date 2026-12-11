#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scraper del catálogo de CineFlix (cineflix.app) para BenitoTv
(v1.7.7, multi-fuente: YetiPelis + CineFlix).

DOMINIO NUEVO (2026-12-10): el dominio viejo (cineflix.click) dejó
de responder a CI con 403 y el sitio se mudó a cineflix.app. El
nuevo dominio NO se scrapea por HTML: su capa de datos es una API
JSON pública en https://api.viewflix.app, sin auth, con UA de
navegador normal (verificado en vivo 2026-12-10: sin Cloudflare,
sin cookies, sin 403; los detalles están en
~/workspace/cineflix-test/new-domain-listings.md y
new-domain-mapping.md).

Qué hace:
  - Enumera el catálogo completo vía API: /peliculas/, /series/ y
    /animes/ con paginación skip/limit (limit=100). Totales
    verificados 2026-12-10: 8.541 películas + 1.187 series + 990
    animes = 10.718 títulos.
  - Por cada título descarga su ficha: películas /peliculas/{id}
    (géneros, actores, sinopsis, imagen); series /series/{id} +
    /temporadas/{id}/capitulos por temporada (nº de temporadas y de
    episodios — NO se descarga la ficha de cada episodio: los
    embeds de los episodios los resuelve la app al reproducir);
    animes igual con /animes/{id} y /temporadas-anime/{id}/episodios
    (con respaldo a /temporadas/{id}/capitulos).
  - Guarda todo en catalogo-cineflix.json (se actualiza página a
    página y se puede reanudar: cada página se vuelve a pedir, pero
    las fichas solo se descargan para títulos nuevos, salvo
    CINEFLIX_REFRESH_DETAIL=1; el estado `fetched_cineflix` solo
    marca qué páginas se completaron, no salta ninguna — antes
    saltaba las páginas 1+ ya marcadas y, si el archivo de sección
    empezaba vacío, sus títulos no llegaban nunca (bug v1.7.8)).

El nuevo dominio NO expone TMDB id en ningún sitio: todo cuelga
de ids internos secuenciales (p. ej. "Pecadores" es el id interno
4875, TMDB 1233413; Grey's Anatomy es la serie interna 1986, TMDB
1416). Los ids internos son POR TIPO (una película y una serie
pueden compartir el mismo número: la serie 1986 es Grey's y la
película 1986 es "Verano del 84"). Por eso cada entrada lleva id =
"cf-<tipo>-<interno>" (p. ej. cf-serie-1986) y el TMDB id lo pega
después scripts/map_tmdb_cineflix.py (búsqueda TMDB por
título+año+tipo, estricta) en el campo `tmdb`; merge_catalogs.py
cruza por ese campo. Las entradas sin mapear conservan su id cf-
y entran al catálogo como solo-CineFlix.

Robustez:
  - Cada petición se reintenta con backoff; un 429 espera y
    reintenta una vez; las páginas fallidas se reintentan al final
    y quedan en _scrape_state.json para el día siguiente.
  - Si un listado falla por completo, el script NO borra el
    catalogo-cineflix.json anterior (el merge lo reutiliza) y sale
    con STATUS claro; el workflow valida el JSON y, si es inválido
    o vacío, sigue solo con YetiPelis.

NO descarga videos, no resuelve servidores, no usa cuentas.
Adaptado para CI: las rutas son relativas a la raíz del repo (el
script vive en scripts/, la raíz es su directorio padre) y se
pueden sobreescribir con variables de entorno. Mismo estilo que
scrape_yetipelis.py: mismo estado de reanudación en
_scrape_state.json (con claves propias fetched_cineflix/
failed_cineflix: NO se tocan las claves de YetiPelis ni de los
enriquecimientos).

  BENITOTV_ROOT           raíz del repo (por defecto: padre de scripts/)
  CINEFLIX_OUT            salida del scrape
                          (por defecto: <root>/catalogo-cineflix.json)
  CINEFLIX_STATE          estado de reanudación
                          (por defecto: <root>/_scrape_state.json)
  CINEFLIX_TYPES          tipos a recorrer, separados por coma
                          (por defecto: peliculas,series,animes)
  CINEFLIX_MAX_TITLES     tope de títulos por ejecución, para pruebas
                          (por defecto 0 = sin tope)
  CINEFLIX_REFRESH_DETAIL 1 = volver a descargar las fichas de los
                          títulos ya guardados (por defecto 0)
  CINEFLIX_DELAY          segundos entre peticiones (por defecto 0.5)

Uso:
  python3 scripts/scrape_cineflix.py [LIMITE]
  LIMITE = nº de páginas (ventanas de 100) por listado
  (0 o ausente = completo). El job diario pasa 5 (las 500 primeras
  entradas de cada listado; el completo manual recorre todo y
  rellena géneros/temporadas de los títulos nuevos).
"""

import json
import math
import os
import re
import sys
import time
import unicodedata
from html import unescape

import requests

API = "https://api.viewflix.app"
SITE = "https://cineflix.app"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
OUT = os.environ.get("CINEFLIX_OUT") or os.path.join(ROOT, "catalogo-cineflix.json")
STATE = os.environ.get("CINEFLIX_STATE") or os.path.join(ROOT, "_scrape_state.json")
TYPES = [t.strip() for t in
         os.environ.get("CINEFLIX_TYPES", "peliculas,series,animes").split(",")
         if t.strip()]
MAX_TITLES = int(os.environ.get("CINEFLIX_MAX_TITLES", "0"))
REFRESH_DETAIL = os.environ.get("CINEFLIX_REFRESH_DETAIL", "0") == "1"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    "Referer": SITE + "/",
}

DELAY = float(os.environ.get("CINEFLIX_DELAY", "0.5"))
TIMEOUT = 20         # segundos por petición
MAX_RETRIES = 3      # reintentos por petición (con backoff)
RETRY_429_SLEEP = 30  # segundos de espera ante un 429, una vez
PAGE_SIZE = 100      # limit de la API (el máximo que usa el frontend)

# Tipo de la API -> tipo del catálogo + segmento de /info/ + clave
# del total y de la lista en la respuesta.
LISTINGS = {
    "peliculas": {
        "tipo": "pelicula",
        "info_seg": "",        # /info/<id>/<slug>-<anio>
        "total_key": "totalPeliculas",
        "list_key": "peliculas",
    },
    "series": {
        "tipo": "serie",
        "info_seg": "serie/",  # /info/serie/<id>/<slug>-<anio>
        "total_key": "totalSeries",
        "list_key": "series",
    },
    "animes": {
        "tipo": "anime",
        "info_seg": "anime/",  # /info/anime/<id>/<slug>-<anio>
        "total_key": "totalAnimes",
        "list_key": "animes",
    },
}

# Géneros en inglés (por si la API trae alguno) -> español, mismo
# mapa que usaba el scraper del dominio viejo. La API trae los
# géneros ya en español (Acción, Terror, Suspense...); el mapa solo
# cubre el caso raro de un nombre en inglés.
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

TITLE_YEAR_RE = re.compile(r"\s*\(\d{4}\)\s*$")


def fetch_json(session, url):
    """GET con reintentos y backoff. Devuelve el JSON o None.
    Un 429 espera RETRY_429_SLEEP y reintenta una vez; el resto de
    fallos (4xx/5xx/red) se reintentan con backoff y al final
    devuelven None. No lanza excepciones."""
    retried_429 = False
    for intento in range(1, MAX_RETRIES + 1):
        try:
            resp = session.get(url, timeout=TIMEOUT)
            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError:
                    print("  [JSON inválido] %s intento %d/%d"
                          % (url, intento, MAX_RETRIES))
            elif resp.status_code == 429 and not retried_429:
                print("  [HTTP 429] %s: se espera %ds y se reintenta"
                      % (url, RETRY_429_SLEEP))
                retried_429 = True
                time.sleep(RETRY_429_SLEEP)
                continue
            else:
                print("  [HTTP %s] %s intento %d/%d"
                      % (resp.status_code, url, intento, MAX_RETRIES))
        except Exception as e:
            print("  [error: %s] %s intento %d/%d"
                  % (type(e).__name__, url, intento, MAX_RETRIES))
        time.sleep(DELAY * intento)
    return None


def norm_genres(raw_names):
    """Lista de nombres de género -> lista en español, sin duplicados."""
    out = []
    for g in raw_names or []:
        g = unescape(str(g)).strip()
        if not g:
            continue
        es = GENRE_ES.get(g.lower(), g)
        if es not in out:
            out.append(es)
    return out


def clean_title(titulo):
    """La API trae el año pegado al título ("Pecadores (2025)"):
    se quita el sufijo " (AAAA)" final; el año vive en `anio`."""
    return TITLE_YEAR_RE.sub("", unescape(titulo or "").strip()).strip()


def slugify(titulo):
    """Slug para la URL de /info/: minúsculas, sin acentos, con
    guiones (igual que el slug del sitio). Los apóstrofes se
    eliminan, no se convierten en guion: "Grey's Anatomy" ->
    "greys-anatomy", como en la URL real del sitio."""
    s = unicodedata.normalize("NFKD", titulo or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("'", "").replace("’", "")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def info_url(tipo_api, internal_id, titulo, anio):
    """URL de la ficha en el sitio: /info/<id>/<slug>-<anio> para
    películas, /info/serie/<id>/... para series y
    /info/anime/<id>/... para animes (verificado en vivo 2026-12-10:
    las tres formas devuelven 200)."""
    seg = LISTINGS[tipo_api]["info_seg"]
    slug = slugify(titulo)
    suffix = "-%s" % anio if anio else ""
    return "%s/info/%s%d/%s%s" % (SITE, seg, internal_id, slug, suffix)


def fetch_detail(session, tipo_api, internal_id):
    """Ficha de un título. Películas: /peliculas/{id} (géneros,
    actores, sinopsis, imagen). Series: /series/{id} (temporadas)
    + /temporadas/{id}/capitulos por temporada (nº de episodios).
    Animes: /animes/{id} + /temporadas-anime/{id}/episodios (con
    respaldo a /temporadas/{id}/capitulos). Devuelve el dict de
    detalle o None si la ficha no cargó."""
    if tipo_api == "peliculas":
        data = fetch_json(session, "%s/peliculas/%d" % (API, internal_id))
        if not isinstance(data, dict):
            return None
        return {"main": data.get("pelicula") or {},
                "generos": data.get("generos") or [],
                "actores": data.get("actores") or [],
                "temporadas": []}
    if tipo_api == "series":
        data = fetch_json(session, "%s/series/%d" % (API, internal_id))
        if not isinstance(data, dict):
            return None
        return {"main": data.get("serie") or {},
                "generos": data.get("generos") or [],
                "actores": data.get("actores") or [],
                "temporadas": data.get("temporadas") or []}
    # animes
    data = fetch_json(session, "%s/animes/%d" % (API, internal_id))
    if not isinstance(data, dict):
        return None
    return {"main": data.get("anime") or {},
            "generos": data.get("generos") or [],
            "actores": data.get("actores") or [],
            "temporadas": data.get("temporadas") or []}


def fetch_episode_count(session, tipo_api, temporada_id):
    """Nº de episodios de una temporada. Series:
    /temporadas/{id}/capitulos; animes: /temporadas-anime/{id}/
    episodios (con respaldo a /temporadas/{id}/capitulos). None si
    no cargó (esa temporada cuenta 0 episodios, sin fallar el
    título)."""
    urls = []
    if tipo_api == "animes":
        urls.append("%s/temporadas-anime/%d/episodios"
                    % (API, temporada_id))
    urls.append("%s/temporadas/%d/capitulos" % (API, temporada_id))
    for url in urls:
        data = fetch_json(session, url)
        if not isinstance(data, dict):
            continue
        eps = data.get("capitulos")
        if eps is None:
            eps = data.get("episodios")
        if isinstance(eps, list):
            return len(eps)
    return None


def build_entry(tipo_api, item, detail):
    """Entrada del catálogo a partir del ítem del listado + su ficha.
    `id` es el id interno con tipo (cf-<tipo>-<interno>, NUNCA un
    TMDB id: el dominio nuevo no lo expone); `tmdb` lo rellena después
    map_tmdb_cineflix.py. Sin ficha (detail None), la entrada sale
    con los datos del listado y se completa en la siguiente
    ejecución."""
    cfg = LISTINGS[tipo_api]
    internal_id = item.get("id")
    titulo = clean_title(item.get("titulo"))
    anio = str(item.get("anio") or "").strip()
    poster = item.get("imagen_portada") or ""
    sinopsis = item.get("descripcion") or ""
    generos = []
    actores = []
    backdrop = ""
    temporadas = 0
    episodios = 0
    if detail is not None:
        main = detail.get("main") or {}
        generos = norm_genres([g.get("nombre") for g in detail.get("generos") or []
                               if isinstance(g, dict)])
        actores = [a.get("nombre") for a in detail.get("actores") or []
                   if isinstance(a, dict) and a.get("nombre")]
        if main.get("descripcion"):
            sinopsis = main["descripcion"]
        if main.get("imagen_url"):
            if not poster:
                poster = main["imagen_url"]
            elif main["imagen_url"] != poster:
                backdrop = main["imagen_url"]
        temporadas = len(detail.get("temporadas") or [])
    return {
        "id": "cf-%s-%s" % (cfg["tipo"], internal_id),
        "tmdb": "",
        "tipo": cfg["tipo"],
        "titulo": titulo,
        "anio": anio,
        "rating": "",
        "generos": generos,
        "poster": poster,
        "backdrop": backdrop,
        "url_cineflix": info_url(tipo_api, internal_id, titulo, anio),
        "sinopsis": sinopsis,
        "actores": actores,
        "temporadas": temporadas,
        "episodios": episodios,
    }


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

    catalogo = {}  # "cf-<tipo>-<id>" -> entrada
    if os.path.exists(OUT):
        try:
            for c in json.load(open(OUT, encoding="utf-8")):
                k = str(c.get("id") or "")
                if k.startswith("cf-"):
                    # v1.7.8: normaliza ids viejos "cf-<n>" a
                    # "cf-<tipo>-<n>" (evita duplicados si el
                    # archivo trae el formato viejo).
                    m_old = re.match(r"^cf-(\d+)$", k)
                    if (m_old and c.get("tipo") in
                            ("pelicula", "serie", "anime")):
                        k = "cf-%s-%s" % (c["tipo"], m_old.group(1))
                        c = dict(c)
                        c["id"] = k
                    catalogo[k] = c
            print("Reanudando: %d títulos ya guardados" % len(catalogo))
        except Exception:
            pass

    # --- alcance de las fallidas (v1.7.8, workflow por partes) ---
    # Cada ejecución solo recorre sus TYPES (CINEFLIX_TYPES): las
    # fallidas de OTROS listados se apartan y NO se reintentan aquí
    # (cada listado las reintenta en su propio job; antes, un job
    # reintentaba fallidas ajenas y metía sus entradas en el archivo
    # de sección equivocado). Al guardar, solo se escriben las
    # propias: el job de publicación une las de cada sección por
    # prefijo. Las claves "detail:cf-<tipo>-N" pertenecen al
    # listado cuya ficha está en este catálogo.
    def _own_failure(f):
        for t in TYPES:
            if f.startswith(t + ":") or f.startswith(t + "/"):
                return True
        if f.startswith("detail:"):
            return f[len("detail:"):] in catalogo
        return False

    failed = [f for f in failed if _own_failure(f)]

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

    def capped():
        return MAX_TITLES > 0 and len(catalogo) >= MAX_TITLES

    def walk_listing(tipo_api):
        """Recorre un listado de la API por ventanas de skip/limit.
        Devuelve (nuevos, ok). ok es False si ni la primera ventana
        cargó (listado fallido)."""
        cfg = LISTINGS[tipo_api]
        label = cfg["tipo"] + "s"
        first = fetch_json(session, "%s/%s/?skip=0&limit=%d"
                           % (API, tipo_api, PAGE_SIZE))
        if not isinstance(first, dict) or not isinstance(
                first.get(cfg["list_key"]), list):
            # Formato "tipo:skip=0" (igual que el resto de páginas):
            # así el reintento del final lo reconoce y, si la página
            # ya se marcó fetched, la fallida se limpia (antes era
            # "tipo/?skip=0&limit=100", que ningún reintento casaba
            # y quedaba para siempre en failed_cineflix).
            failed.append("%s:skip=0" % tipo_api)
            print("  X %s: no cargó la primera ventana" % label)
            return 0, False
        total = first.get(cfg["total_key"]) or 0
        try:
            total = int(total)
        except (TypeError, ValueError):
            total = 0
        pages = max(1, math.ceil(total / PAGE_SIZE)) if total else 1
        if limit:
            pages = min(pages, limit)
        total_new = 0
        for page in range(pages):
            skip = page * PAGE_SIZE
            key = "%s:skip=%d" % (tipo_api, skip)
            # v1.7.8: NO se salta ninguna página por estar en
            # `fetched`. Antes se saltaban las páginas 1+ ya
            # marcadas y, si el archivo de sección empezaba vacío
            # (primera ejecución del workflow por partes), sus
            # títulos no llegaban nunca: cada sección quedaba en
            # 100 entradas (solo la página 0). Ahora cada página
            # se vuelve a pedir y los títulos ya guardados se
            # saltan por id (el `known` de abajo), que es barato:
            # una página de títulos conocidos no descarga fichas.
            data = first if page == 0 else fetch_json(
                session, "%s/%s/?skip=%d&limit=%d"
                % (API, tipo_api, skip, PAGE_SIZE))
            if not isinstance(data, dict) or not isinstance(
                    data.get(cfg["list_key"]), list):
                failed.append(key)
                print("  X %s p.%d (skip=%d): falló"
                      % (label, page + 1, skip))
                continue
            items = data[cfg["list_key"]]
            if not items:
                print("  (p.%d vacía, fin de %s)" % (page + 1, label))
                fetched.add(key)
                break
            new_here = 0
            for item in items:
                if capped():
                    break
                try:
                    internal_id = int(item.get("id"))
                except (TypeError, ValueError):
                    continue
                cf_id = "cf-%s-%d" % (cfg["tipo"], internal_id)
                known = catalogo.get(cf_id)
                if known is not None and not REFRESH_DETAIL:
                    # Título ya guardado: se conserva tal cual (su
                    # ficha ya se descargó en una ejecución anterior;
                    # el mapeo TMDB vive en su campo `tmdb`).
                    continue
                detail = fetch_detail(session, tipo_api, internal_id)
                if detail is None:
                    failed.append("detail:%s" % cf_id)
                    print("  X ficha %s (%s) falló; se guarda con "
                          "datos del listado" % (cf_id, item.get("titulo")))
                entry = build_entry(tipo_api, item, detail)
                if detail is not None and detail.get("temporadas"):
                    eps = 0
                    for temp in detail["temporadas"]:
                        try:
                            tid = int(temp.get("id"))
                        except (TypeError, ValueError):
                            continue
                        n = fetch_episode_count(session, tipo_api, tid)
                        if n is not None:
                            eps += n
                        time.sleep(DELAY)
                    entry["episodios"] = eps
                if known is not None:
                    # Re-frescar: se conservan el tmdb ya mapeado y
                    # los campos que la ficha no trae.
                    entry["tmdb"] = known.get("tmdb") or ""
                    for f in ("rating",):
                        if not entry.get(f) and known.get(f):
                            entry[f] = known[f]
                catalogo[cf_id] = entry
                if known is None:
                    new_here += 1
                time.sleep(DELAY)
            total_new += new_here
            fetched.add(key)
            save_catalog()
            save_state()
            if (page + 1) % 10 == 0 or page == pages - 1:
                print("  %s p.%d/%s: total %d"
                      % (label, page + 1,
                         pages if total else "?", len(catalogo)))
            if capped():
                print("  (tope CINEFLIX_MAX_TITLES=%d alcanzado)"
                      % MAX_TITLES)
                break
            time.sleep(DELAY)
        print("  OK %s: total %d títulos" % (label, len(catalogo)))
        return total_new, True

    print("== Scraper de CineFlix (cineflix.app / api.viewflix.app) ==")
    print("Listados: /peliculas/ + /series/ + /animes/ (API, skip/limit).")
    print()

    ok_any = False
    for tipo_api in TYPES:
        if tipo_api not in LISTINGS:
            print("  ! tipo desconocido en CINEFLIX_TYPES: %s (se ignora)"
                  % tipo_api)
            continue
        print("[%s] %s..." % (tipo_api, LISTINGS[tipo_api]["tipo"] + "s"))
        _new, ok = walk_listing(tipo_api)
        ok_any = ok_any or ok
        if capped():
            break

    # --- reintento de fallidas (una pasada; solo páginas de listado
    # y fichas: las claves "detail:cf-N" se reintentan como fichas) ---
    if failed:
        print("[reintento] %d fallidas..." % len(failed))
        pendientes = [u for u in failed if u not in fetched]
        failed = []
        for url in pendientes:
            if url.startswith("detail:"):
                cf_id = url[len("detail:"):]
                # v1.7.8: las claves viejas "detail:cf-<n>" (sin
                # tipo) ya no resuelven — el título se vuelve a
                # descargar por el listado normal — así que se
                # descartan en vez de quedar para siempre.
                m_id = re.match(r"^cf-(pelicula|serie|anime)-(\d+)$",
                                cf_id)
                if not m_id:
                    continue
                entry = catalogo.get(cf_id)
                if entry is None:
                    failed.append(url)
                    continue
                tipo_api = {"pelicula": "peliculas",
                            "serie": "series",
                            "anime": "animes"}.get(entry.get("tipo"))
                if not tipo_api:
                    failed.append(url)
                    continue
                internal_id = int(m_id.group(2))
                detail = fetch_detail(session, tipo_api, internal_id)
                if detail is None:
                    failed.append(url)
                    continue
                new_entry = build_entry(
                    tipo_api,
                    {"id": internal_id, "titulo": entry.get("titulo"),
                     "anio": entry.get("anio"),
                     "imagen_portada": entry.get("poster"),
                     "descripcion": entry.get("sinopsis")},
                    detail)
                new_entry["tmdb"] = entry.get("tmdb") or ""
                catalogo[cf_id] = new_entry
                time.sleep(DELAY)
                continue
            m = re.match(r"^(peliculas|series|animes):skip=(\d+)$", url)
            if not m:
                failed.append(url)
                continue
            tipo_api, skip = m.group(1), int(m.group(2))
            cfg = LISTINGS[tipo_api]
            data = fetch_json(session, "%s/%s/?skip=%d&limit=%d"
                              % (API, tipo_api, skip, PAGE_SIZE))
            if not isinstance(data, dict) or not isinstance(
                    data.get(cfg["list_key"]), list):
                failed.append(url)
                continue
            fetched.add(url)
            for item in data[cfg["list_key"]]:
                if capped():
                    break
                try:
                    internal_id = int(item.get("id"))
                except (TypeError, ValueError):
                    continue
                cf_id = "cf-%s-%d" % (cfg["tipo"], internal_id)
                if cf_id in catalogo and not REFRESH_DETAIL:
                    continue
                detail = fetch_detail(session, tipo_api, internal_id)
                entry = build_entry(tipo_api, item, detail)
                if cf_id in catalogo:
                    entry["tmdb"] = catalogo[cf_id].get("tmdb") or ""
                catalogo[cf_id] = entry
                time.sleep(DELAY)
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
        print("STATUS: PARTIAL — algún listado, página o ficha falló; "
              "el catálogo es parcial y se reintentará mañana.")
    else:
        print("STATUS: OK")


if __name__ == "__main__":
    main()
