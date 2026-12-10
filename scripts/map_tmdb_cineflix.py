#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mapea las entradas de CineFlix (cineflix.app) a TMDB id (v1.7.7).

El dominio nuevo (cineflix.app / api.viewflix.app) NO expone TMDB id
en ningún sitio: todo cuelga de ids internos secuenciales (p. ej.
"Pecadores" es el id interno 4875, TMDB 1233413; Grey's Anatomy es
la serie interna 1986, TMDB 1416). El único puente es la búsqueda
de TMDB por título+año+tipo (verificado en
~/workspace/cineflix-test/new-domain-mapping.md).

Aceptación ESTRICTA (nunca se fuerza un id dudoso):
  1. Título normalizado EXACTO (título localizado u original de
     TMDB, con o sin artículo inicial) + año EXACTO + tipo
     correcto, en es-MX.
  2. Si no hay candidato o hay varios: año ±1 (es-MX).
  3. Si sigue sin haber: reintento con language=en-US (año exacto
     y luego ±1).
  4. Varios candidatos: desempate por solape de géneros (ids TMDB
     de los géneros de la entrada) y luego por solape de reparto
     (nombres de actores de la ficha CineFlix contra los créditos
     de TMDB, solo para los empatados).
  5. Si sigue ambiguo o no hay candidato: la entrada queda SIN
     MAPEAR y se apunta en cineflix-tmdb-review.json (cola de
     revisión manual) — nunca se inventa un id.

Qué guarda:
  - `tmdb` (string) en la entrada de catalogo-cineflix.json cuando
    el mapeo es aceptado, para que merge_catalogs.py cruce por él.
  - `_scrape_state.json`: `tmdb_cineflix` {cf-id: tmdb} (mapeos
    aceptados; las ejecuciones siguientes solo mapean títulos
    nuevos) y `tmdb_cineflix_unmapped` {cf-id: motivo} (sin
    mapear; no se vuelve a preguntar a TMDB salvo
    CINEFLIX_MAP_REMAP=1).
  - `cineflix-tmdb-review.json`: cola de revisión con los títulos
    sin mapear y sus candidatos (para revisar a mano; el workflow
    la commitea junto al catálogo).

Ritmo: ~0.35 s entre llamadas a TMDB (muy por debajo de su
límite). Un 401 (clave inválida) detiene la ejecución sin fallar
el job; un 429 espera y reintenta una vez. Sin TMDB_API_KEY sale
limpio sin hacer nada (código 0, sin cambios).

  BENITOTV_ROOT       raíz del repo (por defecto: padre de scripts/)
  CINEFLIX_MAP_IN     catálogo CineFlix a mapear
                      (por defecto: <root>/catalogo-cineflix.json)
  CINEFLIX_MAP_OUT    salida (por defecto: igual que IN, in place)
  CINEFLIX_MAP_STATE  estado (por defecto: <root>/_scrape_state.json)
  CINEFLIX_MAP_REVIEW cola de revisión
                      (por defecto: <root>/cineflix-tmdb-review.json)
  CINEFLIX_MAP_LIMIT  títulos por ejecución (por defecto 500)
  CINEFLIX_MAP_REMAP  1 = volver a intentar los sin mapear
                      (por defecto 0)

Uso:
  TMDB_API_KEY=... python3 scripts/map_tmdb_cineflix.py [LIMITE]
  LIMITE = títulos por ejecución (por defecto 500; 0 = todos).
"""

import json
import os
import re
import sys
import time
import unicodedata

import requests

TMDB = "https://api.themoviedb.org/3"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
IN = os.environ.get("CINEFLIX_MAP_IN") or os.path.join(ROOT, "catalogo-cineflix.json")
OUT = os.environ.get("CINEFLIX_MAP_OUT") or IN
STATE = os.environ.get("CINEFLIX_MAP_STATE") or os.path.join(ROOT, "_scrape_state.json")
REVIEW = os.environ.get("CINEFLIX_MAP_REVIEW") or os.path.join(ROOT, "cineflix-tmdb-review.json")
MAP_LIMIT = int(os.environ.get("CINEFLIX_MAP_LIMIT", "500"))
REMAP = os.environ.get("CINEFLIX_MAP_REMAP", "0") == "1"

DELAY = 0.35         # segundos entre llamadas a TMDB
TIMEOUT = 10         # segundos por petición
RETRY_429_SLEEP = 10  # segundos de espera ante un 429, una vez

# Género en español -> ids TMDB (película y TV mezclados: el solape
# es un desempate, no una clave exacta; "Acción y aventura" es 10759
# en TV y 28+12 en cine, así que se guardan los tres).
GENRE_TMDB = {
    "Acción": {28},
    "Acción y aventura": {28, 12, 10759},
    "Animación": {16},
    "Aventura": {12},
    "Bélica": {10752},
    "Bélica y política": {10752, 10768},
    "Ciencia ficción": {878},
    "Ciencia ficción y fantasía": {878, 14, 10765},
    "Comedia": {35},
    "Crimen": {80},
    "Documental": {99},
    "Drama": {18},
    "Familia": {10751},
    "Fantasía": {14},
    "Historia": {36},
    "Infantil": {10751, 16},
    "Misterio": {9648},
    "Música": {10402},
    "Noticias": {10763},
    "Película de TV": {10770},
    "Reality": {10764},
    "Romance": {10749},
    "Suspense": {53},
    "Talk show": {10767},
    "Telenovela": {10766},
    "Terror": {27},
    "Western": {37},
}

ARTICLES = ("the ", "a ", "an ", "el ", "la ", "los ", "las ",
            "un ", "una ", "le ", "les ", "der ", "die ", "das ")


def norm(s):
    """Normaliza un título para comparar: minúsculas, sin acentos
    ni signos, con espacios simples."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def norm_variants(s):
    """Variantes de un título normalizado: tal cual y sin artículo
    inicial ("El protegido" == "Protegido" en TMDB y viceversa)."""
    n = norm(s)
    out = {n}
    for a in ARTICLES:
        if n.startswith(a):
            out.add(n[len(a):])
            break
    return out


def title_matches(cineflix_title, tmdb_result, is_movie):
    """True si el título TMDB (localizado u original) coincide
    EXACTO (normalizado, con o sin artículo) con el de CineFlix."""
    want = norm_variants(cineflix_title)
    fields = ("title", "original_title") if is_movie else ("name", "original_name")
    for f in fields:
        got = norm_variants(tmdb_result.get(f) or "")
        if want & got:
            return True
    return False


def result_year(r, is_movie):
    """Año de un resultado TMDB (release_date / first_air_date)."""
    d = r.get("release_date") if is_movie else r.get("first_air_date")
    try:
        return int(str(d or "")[:4])
    except (TypeError, ValueError):
        return 0


def entry_year(e):
    try:
        return int(str(e.get("anio") or "").strip())
    except (TypeError, ValueError):
        return 0


def genre_overlap(entry, result):
    """Nº de géneros TMDB del resultado que coinciden con los
    géneros de la entrada (vía GENRE_TMDB)."""
    want = set()
    for g in entry.get("generos") or []:
        want |= GENRE_TMDB.get(g, set())
    got = set(result.get("genre_ids") or [])
    return len(want & got)


def cast_overlap(entry, cast_names):
    """Nº de actores de la entrada presentes en el reparto TMDB."""
    want = {norm(a) for a in entry.get("actores") or []}
    got = {norm(a) for a in cast_names}
    return len(want & got)


class TmdbClient:
    """Cliente mínimo de búsqueda TMDB (solo lectura)."""

    def __init__(self, api_key):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "BenitoTv/1.7.7 (+https://github.com/zelttikDevv/BenitoTv)",
            "Accept": "application/json",
        })
        self.api_key = api_key
        self.stopped = False  # 401: clave inválida, parar todo

    def search(self, kind, query, language, year=None):
        """GET /3/search/{movie|tv}. Devuelve la lista `results` o
        None si la llamada falló (red/429/401). Un 401 marca
        `stopped` (el llamador aborta la ejecución)."""
        if self.stopped:
            return None
        params = {"api_key": self.api_key, "language": language,
                  "query": query, "page": 1, "include_adult": "false"}
        if year:
            params["year" if kind == "movie" else "first_air_date_year"] = year
        retried_429 = False
        for intento in range(1, 3):
            try:
                r = self.session.get("%s/search/%s" % (TMDB, kind),
                                     params=params, timeout=TIMEOUT)
            except requests.RequestException:
                time.sleep(DELAY * intento)
                continue
            if r.status_code == 401:
                print("  TMDB 401: clave inválida — se detiene el "
                      "mapeo (revisa TMDB_API_KEY)")
                self.stopped = True
                return None
            if r.status_code == 429 and not retried_429:
                print("  TMDB 429: límite alcanzado — se espera %ds"
                      % RETRY_429_SLEEP)
                retried_429 = True
                time.sleep(RETRY_429_SLEEP)
                continue
            if r.status_code != 200:
                print("  TMDB HTTP %s en search/%s q=%r"
                      % (r.status_code, kind, query))
                time.sleep(DELAY * intento)
                continue
            try:
                data = r.json()
            except ValueError:
                return None
            if isinstance(data, dict) and isinstance(data.get("results"), list):
                return data["results"]
            return None
        return None

    def credits(self, kind, tmdb_id):
        """Nombres del reparto (top billed) de un título TMDB.
        Solo se llama para desempatar; un fallo devuelve []."""
        if self.stopped:
            return []
        try:
            r = self.session.get(
                "%s/%s/%d/credits" % (TMDB, kind, tmdb_id),
                params={"api_key": self.api_key}, timeout=TIMEOUT)
        except requests.RequestException:
            return []
        if r.status_code != 200:
            return []
        try:
            data = r.json()
        except ValueError:
            return []
        cast = data.get("cast") or []
        return [c.get("name") for c in cast[:15]
                if isinstance(c, dict) and c.get("name")]


def pick_candidate(entry, candidates, client, kind, is_movie):
    """Elige entre varios candidatos con título+año válidos.
    Desempate: solape de géneros, luego solape de reparto (con
    llamada a /credits solo para los empatados, máx. 3). Devuelve
    el candidato elegido o None si sigue el empate."""
    if len(candidates) == 1:
        return candidates[0]
    scored = [(genre_overlap(entry, c), c) for c in candidates]
    best = max(s for s, _c in scored)
    tied = [c for s, c in scored if s == best]
    if len(tied) == 1:
        return tied[0]
    # Empate en géneros: reparto (solo los empatados, máx. 3).
    cast_scored = []
    for c in tied[:3]:
        cast = client.credits(kind, c["id"])
        cast_scored.append((cast_overlap(entry, cast), c))
        time.sleep(DELAY)
    best_cast = max(s for s, _c in cast_scored)
    tied_cast = [c for s, c in cast_scored if s == best_cast]
    if len(tied_cast) == 1:
        return tied_cast[0]
    return None


def map_entry(entry, client):
    """Mapea una entrada a TMDB id. Devuelve (tmdb_id_o_None,
    motivo, candidatos_para_revisión). Los pases son, en orden:
    es-MX año exacto -> es-MX año ±1 -> en-US año exacto ->
    en-US año ±1. Cada pase acepta un único candidato con título
    exacto; varios se desempatan por género/reparto."""
    titulo = entry.get("titulo") or ""
    year = entry_year(entry)
    tipo = entry.get("tipo") or ""
    is_movie = tipo == "pelicula"
    kind = "movie" if is_movie else "tv"  # series y animes -> tv
    if not titulo or not year:
        return None, "sin_titulo_o_anio", []
    all_seen = []  # candidatos con título exacto (para la revisión)
    seen_ids = set()

    def collect(results, years):
        cands = []
        for r in results or []:
            try:
                rid = int(r.get("id"))
            except (TypeError, ValueError):
                continue
            if rid in seen_ids:
                continue
            if result_year(r, is_movie) not in years:
                continue
            if not title_matches(titulo, r, is_movie):
                continue
            seen_ids.add(rid)
            cands.append(r)
            all_seen.append(r)
        return cands

    for language in ("es-MX", "en-US"):
        # Pase año exacto.
        results = client.search(kind, titulo, language, year=year)
        if client.stopped:
            return None, "tmdb_401", all_seen
        cands = collect(results, {year})
        if len(cands) == 1:
            return str(cands[0]["id"]), "exacto", []
        if len(cands) > 1:
            pick = pick_candidate(entry, cands, client, kind, is_movie)
            if pick is not None:
                return str(pick["id"]), "exacto_desempate", []
            return None, "ambiguo", cands
        time.sleep(DELAY)
        # Pase año ±1 (sin el año exacto, ya probado).
        results = client.search(kind, titulo, language)
        if client.stopped:
            return None, "tmdb_401", all_seen
        cands = collect(results, {year - 1, year + 1})
        if len(cands) == 1:
            return str(cands[0]["id"]), "anio_pm1", []
        if len(cands) > 1:
            pick = pick_candidate(entry, cands, client, kind, is_movie)
            if pick is not None:
                return str(pick["id"]), "anio_pm1_desempate", []
            return None, "ambiguo", cands
        time.sleep(DELAY)
    if not all_seen:
        return None, "sin_coincidencia", []
    return None, "sin_coincidencia", all_seen


def review_candidate(r, is_movie):
    """Resumen de un candidato TMDB para la cola de revisión."""
    title = r.get("title") if is_movie else r.get("name")
    orig = r.get("original_title") if is_movie else r.get("original_name")
    return {"tmdb": str(r.get("id")),
            "titulo": title or "",
            "titulo_original": orig or "",
            "anio": result_year(r, is_movie)}


def main():
    api_key = os.environ.get("TMDB_API_KEY", "").strip()
    if not api_key:
        print("TMDB_API_KEY no configurada: se omite el mapeo "
              "CineFlix→TMDB (sin cambios, código 0).")
        return 0
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else MAP_LIMIT
    try:
        with open(IN, encoding="utf-8") as f:
            catalog = json.load(f)
        if not isinstance(catalog, list):
            raise ValueError("no es una lista JSON")
    except Exception as e:
        print("No se pudo leer %s: %s (sin cambios, código 0)" % (IN, e))
        return 0
    try:
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    mapped_cache = dict(state.get("tmdb_cineflix", {}))
    unmapped_cache = dict(state.get("tmdb_cineflix_unmapped", {}))
    review = {}
    try:
        with open(REVIEW, encoding="utf-8") as f:
            old_review = json.load(f)
        if isinstance(old_review, list):
            for item in old_review:
                if isinstance(item, dict) and item.get("id"):
                    review[item["id"]] = item
    except (OSError, ValueError):
        pass

    def save():
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(catalog, f, ensure_ascii=False, indent=1)
        state["tmdb_cineflix"] = mapped_cache
        state["tmdb_cineflix_unmapped"] = unmapped_cache
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        with open(REVIEW, "w", encoding="utf-8") as f:
            json.dump(sorted(review.values(),
                             key=lambda r: (r.get("tipo", ""),
                                            r.get("titulo", ""))),
                      f, ensure_ascii=False, indent=1)

    client = TmdbClient(api_key)
    stats = {"mapeados": 0, "ya_mapeados": 0, "sin_mapear": 0,
             "ambiguos": 0, "saltados": 0}
    todo = []
    for e in catalog:
        cf_id = str(e.get("id") or "")
        if not cf_id.startswith("cf-"):
            continue
        if e.get("tmdb"):
            stats["ya_mapeados"] += 1
            mapped_cache.setdefault(cf_id, str(e["tmdb"]))
            continue
        if cf_id in mapped_cache:
            e["tmdb"] = mapped_cache[cf_id]
            stats["ya_mapeados"] += 1
            continue
        if cf_id in unmapped_cache and not REMAP:
            stats["saltados"] += 1
            continue
        todo.append(e)
    if limit:
        todo = todo[:limit]
    print("[TMDB] Mapeando CineFlix→TMDB: %d pendientes (límite %d)..."
          % (len(todo), limit if limit else 0))
    for i, e in enumerate(todo, start=1):
        cf_id = str(e.get("id"))
        tmdb_id, motivo, cands = map_entry(e, client)
        if client.stopped:
            print("  TMDB 401: se detiene el mapeo; lo hecho queda "
                  "guardado.")
            break
        if tmdb_id:
            e["tmdb"] = tmdb_id
            mapped_cache[cf_id] = tmdb_id
            unmapped_cache.pop(cf_id, None)
            review.pop(cf_id, None)
            stats["mapeados"] += 1
        else:
            unmapped_cache[cf_id] = motivo
            is_movie = e.get("tipo") == "pelicula"
            review[cf_id] = {
                "id": cf_id,
                "titulo": e.get("titulo") or "",
                "anio": e.get("anio") or "",
                "tipo": e.get("tipo") or "",
                "motivo": motivo,
                "url_cineflix": e.get("url_cineflix") or "",
                "candidatos": [review_candidate(c, is_movie)
                               for c in cands[:5]],
            }
            stats["sin_mapear"] += 1
            if motivo == "ambiguo":
                stats["ambiguos"] += 1
        if i % 25 == 0:
            save()
            print("  ... %d/%d" % (i, len(todo)))
        time.sleep(DELAY)
    save()
    print("Mapeo CineFlix→TMDB: %(mapeados)d nuevos, "
          "%(ya_mapeados)d ya mapeados, %(sin_mapear)d sin mapear "
          "(%(ambiguos)d ambiguos), %(saltados)d saltados "
          "(en caché sin mapear)" % stats)
    print("Cola de revisión: %s (%d títulos)"
          % (REVIEW, len(review)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
