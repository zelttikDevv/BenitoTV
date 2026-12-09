#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Enriquece el catálogo fusionado con Trakt (v1.7.3).

Trakt (trakt.tv) es una comunidad de cinéfilos/seriéfilos con su
propia API pública y gratis: una llamada devuelve la calificación
de Trakt y el número de votos de Trakt (los usuarios que han
puntuado el título en Trakt). La app de Bryan (BenitoTV,
Development) da un Client ID que basta para las lecturas públicas
(sin OAuth).

  Películas: GET https://api.trakt.tv/movies/{id}/ratings
  Series:    GET https://api.trakt.tv/shows/{id}/ratings
  Cabeceras: Content-Type: application/json
             trakt-api-version: 2
             trakt-api-key: <Client ID>

Respuesta (JSON): {"rating": 9.16, "votes": 50352,
"distribution": {"1": ..., ..., "10": ...}} — rating es la media
0–10, votes el número de usuarios que puntuaron. (Verificado en
vivo: Shawshank tt0111161 → rating 9.16213, votes 50352.) La
distribución 1–10 no se guarda. Con ?extended=all la respuesta
cambia de forma (devuelve las calificaciones externas: trakt,
tmdb, imdb, metascore, rotten_tomatoes, mal, letterboxd) y NO
trae votes — así que NO se usa extended=all: OMDb ya cubre
IMDb/RT/Metacritic, y lo que aporta Trakt son SUS propios votos.

QUÉ ID SE USA (importante): el {id} de la URL es el id de IMDb
("tt..."), NUNCA el id numérico de TMDB. La documentación de
Trakt enumera "Trakt ID, slug, IMDB ID, or TMDB ID" como ids
aceptados, pero varias fuentes independientes (LiveContext,
api.sh, tRakt) solo listan Trakt ID / slug / IMDb para los
endpoints /movies/{id} y /shows/{id}, y un número sin prefijo
colisiona con los ids numéricos propios de Trakt — una resolución
errónea devolvería HTTP 200 con los votos de OTRA película
(corrupción silenciosa). El id de IMDb no tiene ese problema
(empieza por "tt"). Por eso el id de IMDb se resuelve así:
  1. Campo `imdb` guardado en la entrada (si existe — el paso
     OMDb, que corre antes en el workflow, ya lo guarda para
     la mayoría de títulos).
  2. TMDB external_ids: GET /3/movie/{id}/external_ids (o /3/tv/...)
     con TMDB_API_KEY (si está) → imdb_id. Sin TMDB_API_KEY se salta.
  3. Sin id de IMDb resoluble, el título SE SALTA (no se llama con
     el id numérico de TMDB y no se marca; se reintenta en la
     siguiente ejecución, cuando el paso OMDb haya podido guardar
     su `imdb`).
Si más adelante se confirma que Trakt resuelve ids TMDB numéricos
sin ambigüedad, el cambio es de una línea: usar el TMDB id en
`fetch_trakt` cuando no haya `imdb`.

Qué guarda por título:
  - `votos_trakt`: votes de Trakt, entero. Campo NUEVO: NO pisa
    `votos` (sitio), `votos_tmdb` (TMDB) ni `votos_imdb` (IMDb).
    Son conteos de fuentes distintas; la app usa el mayor de los
    cuatro (YetiApi.effectiveVotes). Un 200 con votes válido
    (incluido 0) se guarda y se marca: un título sin votos en
    Trakt no los gana de un día para otro, y así el
    enriquecimiento converge en vez de re-pedir los mismos
    títulos sin votos en cada ejecución.
  - `rating_trakt`: rating de Trakt con 1 decimal, solo si hay
    rating > 0 (una calificación sin votos no sirve para ordenar).
  - `votos_trakt_updated`: fecha (UTC) del enriquecimiento.

Ritmo: 2.000 títulos por ejecución por defecto
(TRAKT_ENRICH_LIMIT, 0 = saltar — el límite de Trakt es generoso:
1.000 llamadas cada 5 minutos, así que el tope es mayor que el
de TMDB/OMDb), reanudable vía _scrape_state.json
(`enriched_trakt`: claves "movie:<id>" / "tv:<id>", donde <id> es
el TMDB id si existe, si no el IMDb id). Si la ficha no carga
(404, red, JSON sin votes), NO se marca y se reintenta en la
siguiente ejecución. Sin TRAKT_CLIENT_ID sale limpio sin hacer
nada (código 0). Un 401/403 (clave inválida) detiene la
ejecución sin fallar el job; un 429 se reintenta una vez tras
esperar 60 s y luego detiene.

Uso:
  TRAKT_CLIENT_ID=... TMDB_API_KEY=... python3 enrich_trakt.py [LIMITE]
  LIMITE = títulos por ejecución (por defecto 2000; 0 = saltar).
  TMDB_API_KEY es opcional (solo para resolver el id de IMDb; sin
  ella se usa el campo `imdb` guardado).
"""

import json
import os
import sys
import time

import requests

TRAKT_BASE = "https://api.trakt.tv"
TMDB_BASE = "https://api.themoviedb.org/3"

# Adaptado para CI (BenitoTv v1.7.3): las rutas son relativas a la raíz
# del repo (el script vive en scripts/, la raíz es su directorio padre)
# y se pueden sobreescribir con variables de entorno.
#
#   BENITOTV_ROOT  raíz del repo (por defecto: padre de scripts/)
#   TRAKT_CATALOGO  catálogo fusionado (por defecto: <root>/catalogo.json,
#                   que el workflow ya copió desde catalogo-merged.json)
#   TRAKT_STATE     estado de reanudación (por defecto:
#                   <root>/_scrape_state.json)
#
# La clave se pasa por la variable de entorno TRAKT_CLIENT_ID (en el
# workflow, desde secrets.TRAKT_CLIENT_ID). TMDB_API_KEY es opcional
# (solo para resolver el id de IMDb vía external_ids).
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
CATALOGO = os.environ.get("TRAKT_CATALOGO") or os.path.join(ROOT, "catalogo.json")
STATE = os.environ.get("TRAKT_STATE") or os.path.join(ROOT, "_scrape_state.json")

DELAY = 0.35         # segundos entre llamadas (~2.9/s; el límite de
TIMEOUT = 10         # Trakt es 1.000 llamadas cada 5 min (~3.3/s):
RETRY_429_SLEEP = 60  # a este ritmo 2.000 llamadas tardan ~12 min y
                     # quedan por debajo del límite)
# Títulos a enriquecer por ejecución. Se puede fijar con
# TRAKT_ENRICH_LIMIT o con el 1er argumento (0 = saltar).
ENRICH_LIMIT = int(os.environ.get("TRAKT_ENRICH_LIMIT", "2000"))

# Ventana de Populares en la app (YetiApi.POPULAR_MIN_YEAR /
# POPULAR_MAX_YEAR): solo los títulos de 2020–2026 pueden entrar
# en la fila, así que el enriquecimiento los atiende primero.
POPULAR_MIN_YEAR = 2020
POPULAR_MAX_YEAR = 2026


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


def trakt_kind(e):
    tipo = e.get("tipo")
    if tipo == "pelicula":
        return "movie"
    if tipo == "serie":
        return "tv"
    return None


def trakt_key(e):
    """Clave de estado de una entrada ("movie:<id>" / "tv:<id>") o
    None si no se puede enriquecer (sin TMDB id y sin `imdb`).
    <id> es el TMDB id si existe (identificador estable del
    catálogo); si no, el IMDb id guardado. La clave es solo un
    marcador de "ya procesado": la llamada a Trakt siempre usa el
    id de IMDb (ver docstring del módulo)."""
    kind = trakt_kind(e)
    if kind is None:
        return None
    tid = tmdb_id_of(e)
    if tid:
        return "%s:%d" % (kind, tid)
    imdb = (e.get("imdb") or "").strip()
    if imdb.startswith("tt"):
        return "%s:%s" % (kind, imdb)
    return None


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
    y el llamador salta el título; nunca detiene la ejecución."""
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


def fetch_trakt(session, kind, imdb_id):
    """Una llamada a Trakt (/movies|/shows/{imdb}/ratings).
    Devuelve (status, dict|None).

    status 0 = error de red (sin respuesta). 401/403 = Client ID
    inválido — el llamador detiene la ejecución. 404 = título no
    encontrado en Trakt: no se marca. 429 = límite — el llamador
    reintenta una vez tras 60 s y luego detiene. 200 con JSON sin
    `votes` numérico: no se marca (payload inesperado).
    """
    resource = "movies" if kind == "movie" else "shows"
    url = "%s/%s/%s/ratings" % (TRAKT_BASE, resource, imdb_id)
    try:
        r = session.get(url, timeout=TIMEOUT)
    except requests.RequestException:
        return 0, None
    if r.status_code in (401, 403):
        return r.status_code, None
    if r.status_code == 404:
        return 404, None
    if r.status_code == 429:
        return 429, None
    if r.status_code != 200:
        return r.status_code, None
    try:
        data = r.json()
    except ValueError:
        return 200, None
    return 200, data


def apply_trakt(e, data, today):
    """Aplica una ficha Trakt (200) a la entrada. Devuelve True si
    trajo `votes` válido (entero >= 0, incluido 0): entonces guarda
    votos_trakt + votos_trakt_updated + rating_trakt si hay rating
    > 0. Sin `votes` numérico no guarda nada y devuelve False (la
    entrada no se marca y se reintenta en la siguiente ejecución).
    Nunca pisa `votos`, `votos_tmdb` ni `votos_imdb`."""
    if not isinstance(data, dict):
        return False
    votes = data.get("votes")
    if isinstance(votes, bool):
        return False
    try:
        votes = int(votes)
    except (TypeError, ValueError):
        return False
    if votes < 0:
        return False
    e["votos_trakt"] = votes
    e["votos_trakt_updated"] = today
    rating = data.get("rating")
    try:
        rv = float(rating)
    except (TypeError, ValueError):
        rv = None
    if rv is not None and rv > 0:
        e["rating_trakt"] = "%.1f" % rv
    return True


def enrich_trakt(session, catalog, enriched_trakt, limit, tmdb_api_key,
                 save=None):
    """Enriquece con Trakt: por cada entrada que aún no esté en
    `enriched_trakt`, resuelve su id de IMDb (campo `imdb` o TMDB
    external_ids), descarga sus votos de Trakt y guarda
    `votos_trakt` (+ `rating_trakt`). Sin id de IMDb resoluble el
    título se salta sin marcar (no se llama con el id numérico de
    TMDB: ver docstring del módulo). Prioridad: títulos de
    2020–2026 primero, luego el resto; dentro de cada grupo, mejor
    valorados primero. `enriched_trakt` persiste en el estado: cada
    ejecución avanza unas `limit` fichas y converge en días. Si la
    ficha no carga, NO se marca (se reintenta en la siguiente
    ejecución). Un 401/403 o un 429 repetido detienen la ejecución
    sin fallar el job. Devuelve (procesados, con_votos_trakt)."""
    if limit <= 0:
        return 0, 0
    today = time.strftime("%Y-%m-%d", time.gmtime())
    cands = []
    for e in catalog:
        k = trakt_key(e)
        if k is not None and k not in enriched_trakt:
            cands.append((k, e))

    def prio(item):
        _k, e = item
        group = 0 if POPULAR_MIN_YEAR <= entry_year(e) <= POPULAR_MAX_YEAR else 1
        return (group, rating_key(e))
    cands.sort(key=prio)

    done = with_votes = 0
    for key, e in cands[:limit]:
        kind, _rest = key.split(":", 1)
        # Id de IMDb: 1. campo `imdb` guardado; 2. TMDB external_ids.
        # Sin él, el título se salta (no se llama con el TMDB id).
        imdb_id = (e.get("imdb") or "").strip()
        if not imdb_id.startswith("tt"):
            imdb_id = ""
            tid = tmdb_id_of(e)
            if tid and tmdb_api_key:
                imdb_id = fetch_tmdb_external_ids(session, kind, tid,
                                                  tmdb_api_key) or ""
            if imdb_id.startswith("tt"):
                e["imdb"] = imdb_id
        if not imdb_id.startswith("tt"):
            # Sin id de IMDb no hay llamada posible: no se marca y
            # se reintentará cuando el paso OMDb guarde su `imdb`.
            continue
        status, data = fetch_trakt(session, kind, imdb_id)
        if status in (401, 403):
            print("  Trakt %d: Client ID inválido — se detiene el "
                  "enriquecimiento (revisa TRAKT_CLIENT_ID)" % status)
            break
        if status == 429:
            print("  Trakt 429: límite alcanzado — se espera %ds y se "
                  "reintenta una vez" % RETRY_429_SLEEP)
            time.sleep(RETRY_429_SLEEP)
            status, data = fetch_trakt(session, kind, imdb_id)
            if status == 429:
                print("  Trakt 429 otra vez: se detiene la ejecución")
                break
        if status != 200 or data is None:
            # 404, red u otro error: no se marca, se reintenta en la
            # siguiente ejecución.
            time.sleep(DELAY)
            continue
        if not apply_trakt(e, data, today):
            # Payload sin `votes` válido: no se marca.
            time.sleep(DELAY)
            continue
        enriched_trakt.add(key)
        done += 1
        if e.get("votos_trakt"):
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
    client_id = os.environ.get("TRAKT_CLIENT_ID", "").strip()
    if not client_id:
        print("TRAKT_CLIENT_ID no configurada: se omite el "
              "enriquecimiento Trakt (sin cambios, código 0).")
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
    enriched_trakt = set(state.get("enriched_trakt", []))

    def save():
        with open(CATALOGO, "w", encoding="utf-8") as f:
            json.dump(catalog, f, ensure_ascii=False)
        state["enriched_trakt"] = sorted(enriched_trakt)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)

    session = requests.Session()
    session.headers.update({
        "Content-Type": "application/json",
        "trakt-api-version": "2",
        "trakt-api-key": client_id,
        "User-Agent": "BenitoTv/1.7.2 (+https://github.com/zelttikDevv/BenitoTv)",
        "Accept": "application/json",
    })
    print("[Trakt] Enriqueciendo con Trakt (límite %d por ejecución)..."
          % limit)
    done, with_votes = enrich_trakt(session, catalog, enriched_trakt,
                                    limit, tmdb_api_key, save=save)
    save()
    total_trakt = sum(1 for e in catalog if e.get("votos_trakt") is not None)
    print("  Trakt: %d fichas procesadas, %d con votos; "
          "total con votos_trakt: %d; enriquecidas: %d"
          % (done, with_votes, total_trakt, len(enriched_trakt)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
