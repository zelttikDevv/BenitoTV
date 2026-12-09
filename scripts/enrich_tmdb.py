#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Enriquece el catálogo fusionado con TMDB (v1.6.3).

TMDB API v3 (gratis, con clave API): cada título se consulta por su
TMDB id, que el catálogo ya trae (las 8.295 entradas con id numérico
+ las yp-... cruzadas con `tmdb`).

  Películas: GET https://api.themoviedb.org/3/movie/{id}?api_key=...&language=es-MX
  Series:    GET https://api.themoviedb.org/3/tv/{id}?api_key=...&language=es-MX

Verificado en la documentación oficial (developer.themoviedb.org,
2026-12-09): base https://api.themoviedb.org/3, auth por `api_key`
en la consulta (o Bearer), parámetro `language` (es-MX), y la
respuesta trae vote_count (entero), vote_average (número),
genres [{id, name}] (en español con language=es-MX), poster_path,
overview, release_date (película) / first_air_date (serie).
TMDB es SOLO metadatos: no da video; la reproducción sigue siendo
por el motor de YetiPelis.

Qué guarda por título:
  - `votos_tmdb`: vote_count de TMDB. Campo NUEVO: NO pisa `votos`
    (el conteo del sitio, por scrape de la ficha YetiPelis). Son
    conteos de fuentes distintas y no son comparables: la app usa
    el mayor de los dos (YetiApi.effectiveVotes).
  - `generos`: nombres en español de TMDB, SOLO si la entrada no
    tiene géneros (los yp-... no traen).
  - `poster`: https://image.tmdb.org/t/p/w500 + poster_path, SOLO
    si la entrada no tiene póster.
  - `sinopsis`: overview en español, SOLO si la entrada no la tiene.
  - `rating`: vote_average con 1 decimal, SOLO si no tiene.
  - `votos_tmdb_updated`: fecha (UTC) del enriquecimiento.

Ritmo: 500 títulos por ejecución por defecto (TMDB_ENRICH_LIMIT,
0 = saltar), reanudable vía _scrape_state.json (`enriched_tmdb`:
claves "movie:<id>" / "tv:<id>"). Si la ficha no carga (404/429/
5xx/red), NO se marca y se reintenta en la siguiente ejecución; si
carga (200) aunque vote_count sea 0, sí se marca. Sin TMDB_API_KEY
sale limpio sin hacer nada (código 0). Ritmo 0.3 s entre llamadas
(~3/s): el límite viejo de 40 peticiones/10 s se quitó en 2019 y el
actual ronda ~40/s — vamos muy por debajo. Un 401 (clave inválida)
detiene la ejecución sin fallar el job.

Uso:
  TMDB_API_KEY=... python3 enrich_tmdb.py [LIMITE]
  LIMITE = títulos por ejecución (por defecto 500; 0 = saltar).
"""

import json
import os
import sys
import time

import requests

BASE = "https://api.themoviedb.org/3"
LANGUAGE = "es-MX"
POSTER_BASE = "https://image.tmdb.org/t/p/w500"

# Adaptado para CI (BenitoTv v1.6.3): las rutas son relativas a la raíz
# del repo (el script vive en scripts/, la raíz es su directorio padre)
# y se pueden sobreescribir con variables de entorno.
#
#   BENITOTV_ROOT  raíz del repo (por defecto: padre de scripts/)
#   TMDB_CATALOGO  catálogo fusionado (por defecto: <root>/catalogo.json,
#                  que el workflow ya copió desde catalogo-merged.json)
#   TMDB_STATE     estado de reanudación (por defecto:
#                  <root>/_scrape_state.json)
#
# La clave se pasa por la variable de entorno TMDB_API_KEY (en el
# workflow, desde secrets.TMDB_API_KEY).
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
CATALOGO = os.environ.get("TMDB_CATALOGO") or os.path.join(ROOT, "catalogo.json")
STATE = os.environ.get("TMDB_STATE") or os.path.join(ROOT, "_scrape_state.json")

DELAY = 0.3          # segundos entre llamadas (~3/s, muy por debajo
TIMEOUT = 10         # del límite de TMDB; ver docstring)
RETRY_429_SLEEP = 10  # segundos de espera ante un 429, una vez

# Títulos a enriquecer por ejecución. Se puede fijar con
# TMDB_ENRICH_LIMIT o con el 1er argumento (0 = saltar).
ENRICH_LIMIT = int(os.environ.get("TMDB_ENRICH_LIMIT", "500"))

# Ventana de Populares en la app (YetiApi.POPULAR_MIN_YEAR /
# POPULAR_MAX_YEAR): solo los títulos de 2020–2026 pueden entrar
# en la fila, así que el enriquecimiento los atiende primero.
POPULAR_MIN_YEAR = 2020
POPULAR_MAX_YEAR = 2026


def tmdb_key(e):
    """Clave TMDB de una entrada ("movie:<id>" / "tv:<id>") o None.

    El TMDB id es el `id` numérico del catálogo (las 8.295 entradas
    del catálogo viejo) o el campo `tmdb` de las yp-... cruzadas.
    """
    tipo = e.get("tipo")
    kind = "movie" if tipo == "pelicula" else "tv" if tipo == "serie" else None
    if kind is None:
        return None
    raw = e.get("id")
    tmdb_id = None
    if isinstance(raw, int):
        tmdb_id = raw
    elif isinstance(raw, str) and raw.isdigit():
        tmdb_id = int(raw)
    elif e.get("tmdb") is not None:
        try:
            tmdb_id = int(e["tmdb"])
        except (TypeError, ValueError):
            tmdb_id = None
    if not tmdb_id or tmdb_id <= 0:
        return None
    return "%s:%d" % (kind, tmdb_id)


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


def fetch_tmdb(session, kind, tmdb_id, api_key):
    """Una llamada a TMDB. Devuelve (status, dict|None).

    status 0 = error de red (sin respuesta). El llamador decide:
    200 marca la entrada; 401 detiene la ejecución (clave inválida);
    429 se reintenta una vez tras esperar; el resto no se marca.
    """
    url = "%s/%s/%d" % (BASE, kind, tmdb_id)
    try:
        r = session.get(url, params={"api_key": api_key,
                                     "language": LANGUAGE},
                        timeout=TIMEOUT)
    except requests.RequestException:
        return 0, None
    if r.status_code != 200:
        return r.status_code, None
    try:
        return 200, r.json()
    except ValueError:
        return 200, None


def apply_tmdb(e, data, today):
    """Aplica una ficha TMDB (200) a la entrada. Devuelve True si
    trajo vote_count (aunque sea 0). Solo rellena los campos que
    faltan, salvo votos_tmdb, que siempre se guarda."""
    if not isinstance(data, dict):
        return False
    vc = data.get("vote_count")
    if vc is None:
        return False
    try:
        vc = int(vc)
    except (TypeError, ValueError):
        return False
    e["votos_tmdb"] = vc
    e["votos_tmdb_updated"] = today
    if not e.get("generos"):
        names = [g.get("name") for g in (data.get("genres") or [])
                 if isinstance(g, dict) and g.get("name")]
        if names:
            e["generos"] = names
    if not e.get("poster"):
        pp = data.get("poster_path")
        if pp:
            e["poster"] = POSTER_BASE + pp
    if not e.get("sinopsis"):
        ov = (data.get("overview") or "").strip()
        if ov:
            e["sinopsis"] = ov
    if not e.get("rating"):
        va = data.get("vote_average")
        try:
            va = float(va)
        except (TypeError, ValueError):
            va = None
        if va is not None and va > 0:
            e["rating"] = "%.1f" % va
    return True


def enrich_tmdb(session, catalog, enriched_tmdb, limit, api_key,
                save=None):
    """Enriquece con TMDB: por cada entrada con TMDB id que aún no
    esté en `enriched_tmdb`, descarga su ficha y guarda `votos_tmdb`
    (+ géneros/póster/sinopsis/rating si faltan). Prioridad: títulos
    de 2020–2026 primero (son los únicos que pueden entrar en
    Populares), luego el resto; dentro de cada grupo, mejor
    valorados primero. `enriched_tmdb` persiste en el estado: cada
    ejecución avanza unas `limit` fichas y converge en días. Si la
    ficha no carga, NO se marca (se reintenta en la siguiente
    ejecución); si carga sin vote_count, sí se marca (no hay votos
    que sacar). Un 401 detiene la ejecución (clave inválida).
    Devuelve (procesados, con_votos_tmdb).
    """
    if limit <= 0:
        return 0, 0
    today = time.strftime("%Y-%m-%d", time.gmtime())
    cands = []
    for e in catalog:
        k = tmdb_key(e)
        if k is not None and k not in enriched_tmdb:
            cands.append((k, e))

    def prio(item):
        _k, e = item
        group = 0 if POPULAR_MIN_YEAR <= entry_year(e) <= POPULAR_MAX_YEAR else 1
        return (group, rating_key(e))
    cands.sort(key=prio)

    done = with_votes = 0
    for key, e in cands[:limit]:
        kind, tmdb_id = key.split(":", 1)
        status, data = fetch_tmdb(session, kind, int(tmdb_id), api_key)
        if status == 401:
            print("  TMDB 401: clave inválida — se detiene el "
                  "enriquecimiento (revisa TMDB_API_KEY)")
            break
        if status == 429:
            print("  TMDB 429: límite alcanzado — se espera %ds y se "
                  "reintenta una vez" % RETRY_429_SLEEP)
            time.sleep(RETRY_429_SLEEP)
            status, data = fetch_tmdb(session, kind, int(tmdb_id), api_key)
            if status == 429:
                print("  TMDB 429 otra vez: se detiene la ejecución")
                break
        if status != 200 or data is None:
            # No se marca: se reintenta en la siguiente ejecución.
            time.sleep(DELAY)
            continue
        enriched_tmdb.add(key)
        done += 1
        if apply_tmdb(e, data, today) and e.get("votos_tmdb"):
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
    api_key = os.environ.get("TMDB_API_KEY", "").strip()
    if not api_key:
        print("TMDB_API_KEY no configurada: se omite el enriquecimiento "
              "TMDB (sin cambios, código 0).")
        return 0
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else ENRICH_LIMIT
    catalog = load_catalog(CATALOGO)
    try:
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    enriched_tmdb = set(state.get("enriched_tmdb", []))

    def save():
        with open(CATALOGO, "w", encoding="utf-8") as f:
            json.dump(catalog, f, ensure_ascii=False)
        state["enriched_tmdb"] = sorted(enriched_tmdb)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)

    session = requests.Session()
    session.headers.update({
        "User-Agent": "BenitoTv/1.6.3 (+https://github.com/zelttikDevv/BenitoTv)",
        "Accept": "application/json",
    })
    print("[TMDB] Enriqueciendo con TMDB (límite %d por ejecución)..."
          % limit)
    done, with_votes = enrich_tmdb(session, catalog, enriched_tmdb,
                                   limit, api_key, save=save)
    save()
    total_tmdb = sum(1 for e in catalog if e.get("votos_tmdb"))
    print("  TMDB: %d fichas procesadas, %d con votos; "
          "total con votos_tmdb: %d; enriquecidas: %d"
          % (done, with_votes, total_tmdb, len(enriched_tmdb)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
