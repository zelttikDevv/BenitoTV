#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Enriquece el catálogo fusionado con OMDb / IMDb (v1.7.3).

OMDb (omdbapi.com) es la vía pública a los datos de IMDb (IMDb no
tiene API propia): una llamada devuelve la calificación de IMDb, el
número de votos de IMDb (imdbVotes), Rotten Tomatoes y Metacritic.
La clave es gratis (1.000 peticiones/día) y Bryan la activó
(2026-12-09).

  Por IMDb id: GET http://www.omdbapi.com/?apikey=...&i=tt0137523&r=json
  Por título: GET http://www.omdbapi.com/?apikey=...&t=Sueño+de+fuga&y=1994&type=movie&r=json

Respuesta (objeto plano, valores string): Title, Year, imdbRating
(p. ej. "9.3", puede ser "N/A"), imdbVotes (p. ej. "3,235,958" —
con comas, puede ser "N/A"), imdbID, Ratings [{Source, Value}]
(IMDb, Rotten Tomatoes, Metacritic). OJO: cada consulta devuelve
HTTP 200 incluso en fallo — un título que no existe viene como
{"Response":"False","Error":"..."}; hay que comprobar `Response`
antes de tocar el resto. Una clave inválida devuelve 401 (o
Response False con "Invalid API key"); el límite diario agotado
devuelve un error de límite.

El ID de IMDb de cada título se resuelve así (en orden):
  1. Campo `imdb` guardado en la entrada (si existe).
  2. TMDB external_ids: GET /3/movie/{id}/external_ids (o /3/tv/...)
     con TMDB_API_KEY (si está) → imdb_id. Sin TMDB_API_KEY se salta.
  3. Búsqueda OMDb por título + año + tipo (t + y + type).

Qué guarda por título:
  - `votos_imdb`: imdbVotes de IMDb, entero (sin comas). Campo
    NUEVO: NO pisa `votos` (sitio) ni `votos_tmdb` (TMDB). Son
    conteos de fuentes distintas; la app usa el mayor de los tres
    (YetiApi.effectiveVotes). Si imdbVotes es "N/A" o falta, NO se
    guarda nada (no se inventa un 0) y la entrada NO se marca.
  - `rating_imdb`: imdbRating con 1 decimal, solo junto a votos
    válidos (una calificación sin votos no sirve para ordenar).
  - `imdb`: el id de IMDb (tt...) resuelto, para no volver a buscarlo.
  - `votos_imdb_updated`: fecha (UTC) del enriquecimiento.

Ritmo: 1.000 títulos por ejecución por defecto (OMDB_ENRICH_LIMIT,
0 = saltar — es el límite diario de la clave gratis), reanudable
vía _scrape_state.json (`enriched_omdb`: claves "movie:<id>" /
"tv:<id>", donde <id> es el TMDB id, el IMDb id o el título
normalizado + año). Si la ficha no carga (Response False, error de
red, votos "N/A"), NO se marca y se reintenta en la siguiente
ejecución; si carga con votos válidos, sí se marca. Sin
OMDB_API_KEY sale limpio sin hacer nada (código 0). Un 401 (clave
inválida) detiene la ejecución sin fallar el job; el límite diario
agotado también detiene la ejecución sin fallar.

Uso:
  OMDB_API_KEY=... TMDB_API_KEY=... python3 enrich_omdb.py [LIMITE]
  LIMITE = títulos por ejecución (por defecto 1000; 0 = saltar).
  TMDB_API_KEY es opcional (solo para resolver el id de IMDb; sin
  ella se usa título+año).
"""

import json
import os
import re
import sys
import time
import unicodedata

import requests

OMDB_BASE = "http://www.omdbapi.com/"
TMDB_BASE = "https://api.themoviedb.org/3"

# Adaptado para CI (BenitoTv v1.7.3): las rutas son relativas a la raíz
# del repo (el script vive en scripts/, la raíz es su directorio padre)
# y se pueden sobreescribir con variables de entorno.
#
#   BENITOTV_ROOT  raíz del repo (por defecto: padre de scripts/)
#   OMDB_CATALOGO  catálogo fusionado (por defecto: <root>/catalogo.json,
#                  que el workflow ya copió desde catalogo-merged.json)
#   OMDB_STATE     estado de reanudación (por defecto:
#                  <root>/_scrape_state.json)
#
# Las claves se pasan por variables de entorno (en el workflow, desde
# secrets.OMDB_API_KEY y secrets.TMDB_API_KEY).
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
CATALOGO = os.environ.get("OMDB_CATALOGO") or os.path.join(ROOT, "catalogo.json")
STATE = os.environ.get("OMDB_STATE") or os.path.join(ROOT, "_scrape_state.json")

DELAY = 0.3          # segundos entre llamadas OMDb (~3/s; la clave
TIMEOUT = 10         # gratis no publica límite por segundo, pero el
RETRY_429_SLEEP = 10  # tope diario es 1.000: a este ritmo 1.000
                     # llamadas tardan ~5 min por ejecución)
# Títulos a enriquecer por ejecución. Se puede fijar con
# OMDB_ENRICH_LIMIT o con el 1er argumento (0 = saltar).
ENRICH_LIMIT = int(os.environ.get("OMDB_ENRICH_LIMIT", "1000"))

# Ventana de Populares en la app (YetiApi.POPULAR_MIN_YEAR /
# POPULAR_MAX_YEAR): solo los títulos de 2020–2026 pueden entrar
# en la fila, así que el enriquecimiento los atiende primero.
POPULAR_MIN_YEAR = 2020
POPULAR_MAX_YEAR = 2026


def norm_title(t):
    t = unicodedata.normalize("NFKD", (t or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", t)


def tmdb_id_of(e):
    """TMDB id de una entrada (int) o None (mismo criterio que
    enrich_tmdb: id numérico, o campo `tmdb` de las yp-...)."""
    raw = e.get("id")
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str) and raw.isdigit():
        return int(raw) if int(raw) > 0 else None
    try:
        t = int(e.get("tmdb"))
        return t if t > 0 else None
    except (TypeError, ValueError):
        return None


def omdb_kind(e):
    tipo = e.get("tipo")
    if tipo == "pelicula":
        return "movie"
    if tipo == "serie":
        return "tv"
    return None


def omdb_key(e):
    """Clave de estado de una entrada ("movie:<id>" / "tv:<id>") o
    None si no se puede enriquecer (sin TMDB id, sin `imdb` y sin
    título usable). <id> es el TMDB id si existe; si no, el IMDb id
    guardado; si no, el título normalizado + año (búsqueda por
    título)."""
    kind = omdb_kind(e)
    if kind is None:
        return None
    tid = tmdb_id_of(e)
    if tid:
        return "%s:%d" % (kind, tid)
    imdb = (e.get("imdb") or "").strip()
    if imdb.startswith("tt"):
        return "%s:%s" % (kind, imdb)
    title = norm_title(e.get("titulo"))
    if not title:
        return None
    return "%s:title:%s-%s" % (kind, title, str(e.get("anio") or ""))


def entry_year(e):
    try:
        return int(str(e.get("anio") or "").strip())
    except (TypeError, ValueError):
        return 0


def rating_key(e):
    try:
        r = float(e.get("rating") or 0)
    except (TypeError, ValueError):
        r = 0.0
    return -2.0 if r >= 10.0 else -r


def fetch_tmdb_external_ids(session, kind, tmdb_id, tmdb_api_key):
    """ID de IMDb de un título vía TMDB external_ids (o None si no
    se puede: sin clave, 404, red...). Cualquier fallo devuelve None
    y el llamador cae al título+año; nunca detiene la ejecución."""
    url = "%s/%s/%d/external_ids" % (TMDB_BASE, kind, tmdb_id)
    try:
        r = session.get(url, params={"api_key": tmdb_api_key},
                        timeout=TIMEOUT)
    except requests.RequestException:
        return None
    if r.status_code != 200:
        return None
    try:
        data = r.json()
    except ValueError:
        return None
    imdb = (data.get("imdb_id") or "").strip() if isinstance(data, dict) else ""
    return imdb if imdb.startswith("tt") else None


def fetch_omdb(session, params, api_key):
    """Una llamada a OMDb. Devuelve (status, dict|None).

    status 0 = error de red (sin respuesta). 401 = clave inválida
    (HTTP 401, o Response False con "Invalid API key") — el llamador
    detiene la ejecución. 429 = límite (HTTP 429, o error de límite
    en el JSON) — el llamador reintenta una vez y luego detiene.
    200 con Response "False" es un título no encontrado: no se marca.
    OMDb devuelve HTTP 200 incluso en fallo, así que hay que mirar
    el JSON, no solo el status.
    """
    try:
        r = session.get(OMDB_BASE,
                        params=dict(params, apikey=api_key, r="json"),
                        timeout=TIMEOUT)
    except requests.RequestException:
        return 0, None
    if r.status_code == 401:
        return 401, None
    if r.status_code == 429:
        return 429, None
    if r.status_code != 200:
        return r.status_code, None
    try:
        data = r.json()
    except ValueError:
        return 200, None
    if isinstance(data, dict) and data.get("Response") == "False":
        err = str(data.get("Error") or "")
        if "Invalid API key" in err:
            return 401, None
        if "limit" in err.lower():
            return 429, None
    return 200, data


def parse_imdb_votes(raw):
    """imdbVotes ("3,235,958" / "N/A" / ausente) → int o None.
    "N/A" o no numérico = None (no se inventa un 0)."""
    if raw is None:
        return None
    s = str(raw).strip().replace(",", "")
    if not s or s.upper() == "N/A":
        return None
    try:
        v = int(s)
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def apply_omdb(e, data, today):
    """Aplica una ficha OMDb (200 + Response True) a la entrada.
    Devuelve True solo si trajo votos_imdb válidos (entonces guarda
    votos_imdb + votos_imdb_updated + rating_imdb si hay + imdb).
    Con votos "N/A" no guarda nada y devuelve False (la entrada no
    se marca y se reintenta en la siguiente ejecución)."""
    if not isinstance(data, dict):
        return False
    if data.get("Response") != "True":
        return False
    votes = parse_imdb_votes(data.get("imdbVotes"))
    if votes is None:
        return False
    e["votos_imdb"] = votes
    e["votos_imdb_updated"] = today
    rating = data.get("imdbRating")
    try:
        rv = float(rating)
    except (TypeError, ValueError):
        rv = None
    if rv is not None and rv > 0:
        e["rating_imdb"] = "%.1f" % rv
    imdb_id = (data.get("imdbID") or "").strip()
    if imdb_id.startswith("tt"):
        e["imdb"] = imdb_id
    return True


def enrich_omdb(session, catalog, enriched_omdb, limit, omdb_api_key,
                tmdb_api_key, save=None):
    """Enriquece con OMDb: por cada entrada que aún no esté en
    `enriched_omdb`, resuelve su IMDb id (campo `imdb`, TMDB
    external_ids, o título+año), descarga su ficha OMDb y guarda
    `votos_imdb` (+ `rating_imdb` e `imdb`). Prioridad: títulos de
    2020–2026 primero, luego el resto; dentro de cada grupo, mejor
    valorados primero. `enriched_omdb` persiste en el estado: cada
    ejecución avanza unas `limit` fichas y converge en días. Si la
    ficha no carga o no trae votos, NO se marca (se reintenta en la
    siguiente ejecución). Un 401 o el límite diario agotado detienen
    la ejecución sin fallar el job. Devuelve (procesados,
    con_votos_imdb)."""
    if limit <= 0:
        return 0, 0
    today = time.strftime("%Y-%m-%d", time.gmtime())
    cands = []
    for e in catalog:
        k = omdb_key(e)
        if k is not None and k not in enriched_omdb:
            cands.append((k, e))

    def prio(item):
        _k, e = item
        group = 0 if POPULAR_MIN_YEAR <= entry_year(e) <= POPULAR_MAX_YEAR else 1
        return (group, rating_key(e))
    cands.sort(key=prio)

    done = with_votes = 0
    for key, e in cands[:limit]:
        kind, _rest = key.split(":", 1)
        # 1. IMDb id guardado; 2. TMDB external_ids; 3. título+año.
        imdb_id = (e.get("imdb") or "").strip()
        if not imdb_id.startswith("tt"):
            imdb_id = ""
            tid = tmdb_id_of(e)
            if tid and tmdb_api_key:
                imdb_id = fetch_tmdb_external_ids(session, kind, tid,
                                                  tmdb_api_key) or ""
            if imdb_id.startswith("tt"):
                e["imdb"] = imdb_id
        if imdb_id.startswith("tt"):
            params = {"i": imdb_id}
        else:
            title = (e.get("titulo") or "").strip()
            if not title:
                continue
            params = {"t": title,
                      "type": "movie" if kind == "movie" else "series"}
            year = entry_year(e)
            if year > 0:
                params["y"] = str(year)
        status, data = fetch_omdb(session, params, omdb_api_key)
        if status == 401:
            print("  OMDb 401: clave inválida — se detiene el "
                  "enriquecimiento (revisa OMDB_API_KEY)")
            break
        if status == 429:
            print("  OMDb 429/límite: se espera %ds y se reintenta "
                  "una vez" % RETRY_429_SLEEP)
            time.sleep(RETRY_429_SLEEP)
            status, data = fetch_omdb(session, params, omdb_api_key)
            if status == 429:
                print("  OMDb límite otra vez: se detiene la ejecución "
                      "(la cuota diaria es 1.000)")
                break
        if status != 200 or data is None:
            # No se marca: se reintenta en la siguiente ejecución.
            time.sleep(DELAY)
            continue
        if not apply_omdb(e, data, today):
            # Título no encontrado, o votos "N/A": no se marca.
            time.sleep(DELAY)
            continue
        enriched_omdb.add(key)
        resolved = (e.get("imdb") or "").strip()
        if resolved.startswith("tt"):
            # El mismo título por su otro identificador: no volver
            # a pedirlo (la próxima vez se resolverá por TMDB id,
            # por `imdb` guardado o por título).
            enriched_omdb.add("%s:%s" % (kind, resolved))
        done += 1
        if e.get("votos_imdb"):
            with_votes += 1
        if save is not None and done % 25 == 0:
            save()
        time.sleep(DELAY)
    return done, with_votes


def load_catalog(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return d if isinstance(d, list) else d.get("titles", [])


def main():
    api_key = os.environ.get("OMDB_API_KEY", "").strip()
    if not api_key:
        print("OMDB_API_KEY no configurada: se omite el enriquecimiento "
              "OMDb (sin cambios, código 0).")
        return 0
    tmdb_api_key = os.environ.get("TMDB_API_KEY", "").strip()
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else ENRICH_LIMIT
    catalog = load_catalog(CATALOGO)
    try:
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    enriched_omdb = set(state.get("enriched_omdb", []))

    def save():
        with open(CATALOGO, "w", encoding="utf-8") as f:
            json.dump(catalog, f, ensure_ascii=False)
        state["enriched_omdb"] = sorted(enriched_omdb)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)

    session = requests.Session()
    session.headers.update({
        "User-Agent": "BenitoTv/1.7.2 (+https://github.com/zelttikDevv/BenitoTv)",
        "Accept": "application/json",
    })
    print("[OMDb] Enriqueciendo con OMDb/IMDb (límite %d por ejecución)..."
          % limit)
    done, with_votes = enrich_omdb(session, catalog, enriched_omdb,
                                   limit, api_key, tmdb_api_key, save=save)
    save()
    total_imdb = sum(1 for e in catalog if e.get("votos_imdb"))
    print("  OMDb: %d fichas procesadas, %d con votos; "
          "total con votos_imdb: %d; enriquecidas: %d"
          % (done, with_votes, total_imdb, len(enriched_omdb)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
