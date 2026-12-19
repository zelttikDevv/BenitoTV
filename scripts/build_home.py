#!/usr/bin/env python3
"""Genera home.json (filas del inicio precalculadas) desde catalogo.json.

Espejo exacto de la lógica de filas de la app (YetiApi.java):
parseCatalog, isLatinTitle/browsableTitles, ratingNum, BY_YEAR_FIRST /
BY_RECOMMENDATION / recommendationScore / effectiveVotes / voteTier,
popularByRating, topRecommended/heroCarousel y buildHomeSections.
La paridad contra el Java real se verifica con tools/HomeParity.java
en el repo de la app (ver PLAN v1.8.8 Fase A).

Uso: build_home.py [catalogo.json] [home.json]
Solo stdlib. Salida JSON compacta y determinista (generated_at es el
único campo volátil).
"""

import json
import math
import re
import sys
import unicodedata
from datetime import datetime, timezone
from functools import cmp_to_key

SITE = "https://yetipelis.com"
CF_PREFIX = "https://cineflix.app/info/"

POPULAR_MIN_VOTES = 10000
POPULAR_MIN_YEAR = 2020
POPULAR_MAX_YEAR = 2026  # CURRENT_YEAR en YetiApi
SCORE_VOTE_WEIGHT = 0.5
SCORE_YEAR_STEP = 0.1
HERO_SLIDES = 6


# ------------------------------------------------- Semántica Java/org.json

def java_trim(s):
    """String.trim(): quita caracteres <= U+0020 por ambos extremos."""
    i, j = 0, len(s)
    while i < j and ord(s[i]) <= 0x20:
        i += 1
    while j > i and ord(s[j - 1]) <= 0x20:
        j -= 1
    return s[i:j]


def _java_double_str(v):
    """Double.toString aproximado (solo para optString de números)."""
    if math.isnan(v):
        return "NaN"
    if math.isinf(v):
        return "Infinity" if v > 0 else "-Infinity"
    if v == 0:
        return "-0.0" if math.copysign(1.0, v) < 0 else "0.0"
    r = repr(v)
    if "e" in r or "E" in r:
        mant, exp = re.split("[eE]", r)
        if "." not in mant:
            mant += ".0"
        return "%sE%d" % (mant, int(exp))
    return r


def _number_to_string(v):
    """JSONObject.numberToString (Android): entero si el double es entero."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isfinite(v) and v == int(v) and abs(v) < 9.223372036854776e18:
            return str(int(v))
        return _java_double_str(v)
    return str(v)


def _json_compact(v):
    """toString() de JSONArray/JSONObject para optString de no-escalares."""
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def opt_string(obj, key, fallback=""):
    """JSONObject.optString / JSONArray.optString(key o índice)."""
    if isinstance(obj, dict):
        if key not in obj:
            return fallback
        v = obj[key]
    elif isinstance(obj, list):
        if not isinstance(key, int) or key < 0 or key >= len(obj):
            return fallback
        v = obj[key]
    else:
        return fallback
    if v is None:
        return fallback
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _number_to_string(v)
    return _json_compact(v)


_INT_RE = re.compile(r"^[+-]?[0-9]+$")


def java_parse_int(s):
    """Integer.parseInt: signo opcional + dígitos Nd; rango int32."""
    if not s:
        return None
    body = s[1:] if s[0] in "+-" else s
    if not body:
        return None
    for ch in body:
        if unicodedata.category(ch) != "Nd":
            return None
    try:
        v = int(s)
    except ValueError:
        return None
    if v < -2147483648 or v > 2147483647:
        return None
    return v


def _java_parse_long(s):
    if not s:
        return None
    body = s[1:] if s[0] in "+-" else s
    if not body or not _INT_RE.match(s):
        return None
    v = int(s)
    if v < -9223372036854775808 or v > 9223372036854775807:
        return None
    return v


# Gramática de Double.parseDouble (decimal y hexadecimal, sufijos f/d).
_JAVA_DOUBLE_RE = re.compile(
    r"^[+-]?(?:NaN|Infinity"
    r"|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[fFdD]?"
    r"|0[xX](?:[0-9a-fA-F]+(?:\.[0-9a-fA-F]*)?|\.[0-9a-fA-F]+)"
    r"[pP][+-]?[0-9]+[fFdD]?)$")


def java_parse_double(s):
    """Double.parseDouble: recorta blancos (trim) y valida la gramática."""
    if s is None:
        return None
    t = java_trim(s)
    if not _JAVA_DOUBLE_RE.match(t):
        return None
    neg = t.startswith("-")
    body = t[1:] if t[0] in "+-" else t
    if body == "NaN":
        return float("nan")
    if body == "Infinity":
        return float("-inf") if neg else float("inf")
    if body[-1] in "fFdD":
        body = body[:-1]
    try:
        if body.lower().startswith("0x"):
            v = float.fromhex(body)
        else:
            v = float(body)
    except ValueError:
        return None
    return -v if neg else v


def _double_to_int(v):
    """Narrowing double->int de Java: trunca, satura, NaN->0."""
    if math.isnan(v):
        return 0
    if v >= 2147483647:
        return 2147483647
    if v <= -2147483648:
        return -2147483648
    return int(v)  # truncamiento hacia cero


def _long_to_int(v):
    """Narrowing long->int de Java: bits bajos (wrap)."""
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v >= 0x80000000 else v


def opt_int(obj, key, fallback=0):
    """JSONObject.optInt: Number->intValue; String->Long/Double; resto fallback."""
    if not isinstance(obj, dict) or key not in obj:
        return fallback
    v = obj[key]
    if isinstance(v, bool) or v is None:
        return fallback
    if isinstance(v, int):
        return _long_to_int(v)
    if isinstance(v, float):
        return _double_to_int(v)
    if isinstance(v, str):
        lv = _java_parse_long(v)
        if lv is not None:
            return _long_to_int(lv)
        dv = java_parse_double(v)
        if dv is not None:
            return _double_to_int(dv)
        return fallback
    return fallback


def html_unescape(s):
    """YetiApi.htmlUnescape: 5 reemplazos en el mismo orden."""
    if s is None:
        return None
    return (s.replace("&amp;", "&").replace("&quot;", '"')
             .replace("&#039;", "'").replace("&lt;", "<")
             .replace("&gt;", ">"))


def normalize_genre(raw):
    """YetiApi.normalizeGenre (toLowerCase Unicode, sin locale turco)."""
    if raw is None:
        return None
    g = java_trim(html_unescape(raw))
    low = g.lower()
    if low in ("sci-fi & fantasy", "sci-fi", "science fiction"):
        return "Ciencia ficción y Fantasía"
    if low == "action & adventure":
        return "Acción y aventura"
    if low == "soap":
        return "Telenovela"
    if low == "kids":
        return "Infantil"
    if low == "war & politics":
        return "Bélica y Política"
    if low == "talk":
        return "Talk show"
    if low == "news":
        return "Noticias"
    if low == "reality":
        return "Reality"
    return g


# ------------------------------------------------------------- Parseo

class Title(object):
    __slots__ = ("id", "tmdb_id", "type", "title", "rating", "year",
                 "votos", "votos_tmdb", "votos_imdb", "votos_trakt",
                 "poster_url", "backdrop_url", "url", "url_cineflix",
                 "genres")


def parse_catalog(arr):
    """YetiApi.parseCatalog sobre el array ya cargado."""
    out = []
    if not isinstance(arr, list):
        return out
    for o in arr:
        if not isinstance(o, dict):
            continue
        tid = java_trim(opt_string(o, "id", ""))
        if len(tid) == 0:
            continue
        tmdb_id = java_parse_int(tid)
        if tmdb_id is None:
            tmdb_id = -1
        titulo = java_trim(opt_string(o, "titulo", ""))
        if len(titulo) == 0:
            continue
        t = Title()
        t.id = tid
        t.tmdb_id = tmdb_id
        t.type = "tv" if opt_string(o, "tipo", "") == "serie" else "movie"
        t.title = html_unescape(titulo)
        anio = java_trim(opt_string(o, "anio", ""))
        rating = java_trim(opt_string(o, "rating", ""))
        t.rating = rating if len(rating) > 0 else None
        year = java_parse_int(anio)
        t.year = year if year is not None else 0
        t.votos = opt_int(o, "votos", 0)
        t.votos_tmdb = opt_int(o, "votos_tmdb", 0)
        t.votos_imdb = opt_int(o, "votos_imdb", 0)
        t.votos_trakt = opt_int(o, "votos_trakt", 0)
        poster = java_trim(opt_string(o, "poster", ""))
        backdrop = java_trim(opt_string(o, "backdrop", ""))
        t.poster_url = poster if len(poster) > 0 else backdrop
        t.backdrop_url = backdrop if len(backdrop) > 0 else None
        page = java_trim(opt_string(o, "url", ""))
        if len(page) == 0:
            page = java_trim(opt_string(o, "watch", ""))
        t.url = page if page.startswith(SITE + "/") else None
        cf = java_trim(opt_string(o, "url_cineflix", ""))
        t.url_cineflix = cf if cf.startswith(CF_PREFIX) else None
        t.genres = []
        g = o.get("generos")
        if isinstance(g, list):
            for j in range(len(g)):
                gn = normalize_genre(opt_string(g, j, ""))
                if gn is not None and len(gn) > 0 and gn not in t.genres:
                    t.genres.append(gn)
        out.append(t)
    return out


# -------------------------------------------------- Filtro de idioma

def _is_latin_code_point(cp):
    if 0x20 <= cp <= 0x7E:
        return True
    if 0xA0 <= cp <= 0x24F:
        return True
    if 0x1E00 <= cp <= 0x1EFF:
        return True
    if 0x300 <= cp <= 0x36F:
        return True
    if 0x2000 <= cp <= 0x206F:
        return True
    if 0x2070 <= cp <= 0x209F:
        return True
    if 0x20A0 <= cp <= 0x20BF:
        return True
    return False


def is_latin_title(title):
    if title is None or len(title) == 0:
        return True
    for ch in title:
        if not _is_latin_code_point(ord(ch)):
            return False
    return True


def browsable_titles(catalog):
    return [t for t in catalog if t is not None and is_latin_title(t.title)]


# ------------------------------------------------------- Ordenación

def rating_num(t):
    if t.rating is None:
        return -1.0
    r = java_parse_double(java_trim(t.rating))
    if r is None:
        return -1.0
    if r >= 10.0:
        return -1.0
    return r


def effective_votes(t):
    if t is None:
        return 0
    return max(max(t.votos, t.votos_tmdb), max(t.votos_imdb, t.votos_trakt))


def vote_tier(t):
    v = effective_votes(t)
    if v >= 100000:
        return 0
    if v >= 10000:
        return 1
    if v >= 1000:
        return 2
    if v >= 100:
        return 3
    return 4


def in_popular_window(t):
    return t is not None and POPULAR_MIN_YEAR <= t.year <= POPULAR_MAX_YEAR


def popular_eligible(t):
    if not in_popular_window(t):
        return False
    return effective_votes(t) >= POPULAR_MIN_VOTES


def recommendation_score(t):
    if t is None:
        return -1.0
    r = rating_num(t)
    if r < 0:
        r = 0.0
    arg = 1 + effective_votes(t)
    if arg > 0:
        logv = math.log10(arg)
    elif arg == 0:
        logv = float("-inf")  # Math.log10(0)
    else:
        logv = float("nan")  # Math.log10(negativo)
    votes = SCORE_VOTE_WEIGHT * logv
    recency = 0.0
    if POPULAR_MIN_YEAR <= t.year <= POPULAR_MAX_YEAR:
        recency = SCORE_YEAR_STEP * (t.year - POPULAR_MIN_YEAR)
    return r + votes + recency


def _double_compare(a, b):
    """Double.compare: NaN es el mayor; -0.0 < 0.0."""
    if a < b:
        return -1
    if a > b:
        return 1
    if a == b:
        if a == 0.0:
            sa = math.copysign(1.0, a)
            sb = math.copysign(1.0, b)
            if sa != sb:
                return -1 if sa < sb else 1
        return 0
    # Al menos uno es NaN (las comparaciones anteriores fueron falsas).
    if math.isnan(a) and math.isnan(b):
        return 0
    return 1 if math.isnan(a) else -1


def _utf16_key(s):
    """Orden de String.compareTo: unidades de código UTF-16."""
    return s.encode("utf-16-be", "surrogatepass")


def _cmp_recommendation(a, b):
    c = _double_compare(recommendation_score(b), recommendation_score(a))
    if c != 0:
        return c
    c = _double_compare(rating_num(b), rating_num(a))
    if c != 0:
        return c
    ea, eb = effective_votes(a), effective_votes(b)
    if ea != eb:
        return -1 if eb < ea else 1  # Integer.compare(eb, ea)
    ta = "" if a.title is None else a.title
    tb = "" if b.title is None else b.title
    ka, kb = _utf16_key(ta), _utf16_key(tb)
    if ka == kb:
        return 0
    return -1 if ka < kb else 1


def _cmp_year_first(a, b):
    if a.year != b.year:
        return -1 if b.year < a.year else 1  # Integer.compare(b.year, a.year)
    ta, tb = vote_tier(a), vote_tier(b)
    if ta != tb:
        return -1 if ta < tb else 1
    return _cmp_recommendation(a, b)


def by_year_first(items):
    return sorted(items, key=cmp_to_key(_cmp_year_first))


def popular_by_rating(items):
    eligible, voted, rest = [], [], []
    for t in items:
        if not in_popular_window(t):
            continue
        if popular_eligible(t):
            eligible.append(t)
        elif effective_votes(t) > 0:
            voted.append(t)
        else:
            rest.append(t)
    out = []
    for group in (eligible, voted, rest):
        for t in by_year_first(group):
            if len(out) >= 20:
                break
            out.append(t)
    return out


def top_recommended(catalog, max_n):
    if catalog is None or max_n <= 0:
        return []
    inside = [t for t in browsable_titles(catalog) if in_popular_window(t)]
    inside.sort(key=cmp_to_key(_cmp_year_first))
    return inside[:max_n]


def hero_carousel(catalog):
    top = top_recommended(catalog, 50)
    out = []
    seen = set()
    for t in top:
        if len(out) >= HERO_SLIDES:
            break
        if t.backdrop_url is not None and len(t.backdrop_url) > 0:
            out.append(t)
            seen.add(id(t))
    for t in top:
        if len(out) >= HERO_SLIDES:
            break
        if id(t) not in seen:
            out.append(t)
            seen.add(id(t))
    return out


def build_home_sections(catalog):
    """Devuelve [(titulo_seccion, genero_o_None, [Title...]), ...]."""
    out = []
    if not catalog:
        return out
    catalog = browsable_titles(catalog)
    if not catalog:
        return out
    movies, series = [], []
    for t in catalog:
        if t.type == "tv":
            series.append(t)
        else:
            movies.append(t)
    pm = popular_by_rating(movies)
    if pm:
        out.append(("Películas populares", None, pm))
    ps = popular_by_rating(series)
    if ps:
        out.append(("Series populares", None, ps))
    by_genre = {}
    for t in catalog:
        for g in t.genres:
            by_genre.setdefault(g, []).append(t)
    entries = sorted(by_genre.items(), key=lambda e: -len(e[1]))
    for genre, titles in entries:
        if len(out) >= 10:
            break
        items = by_year_first(titles)[:20]
        if items:
            out.append((genre, genre, items))
    return out


# ------------------------------------------------------------- Salida

def entry_of(t):
    return {
        "id": t.id,
        "tipo": "serie" if t.type == "tv" else "pelicula",
        "titulo": t.title,
        "anio": t.year,
        "rating": t.rating,
        "votos": t.votos,
        "votos_tmdb": t.votos_tmdb,
        "votos_imdb": t.votos_imdb,
        "votos_trakt": t.votos_trakt,
        "generos": list(t.genres),
        "poster": t.poster_url,
        "backdrop": t.backdrop_url,
        "has_url": t.url is not None,
        "has_cf": t.url_cineflix is not None,
    }


def build_home(catalog_arr):
    catalog = parse_catalog(catalog_arr)
    hero = hero_carousel(catalog)
    sections = build_home_sections(catalog)
    return {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"),
        "catalog_count": len(catalog_arr) if isinstance(
            catalog_arr, list) else 0,
        "hero": [entry_of(t) for t in hero],
        "rows": [
            {"title": title, "genre": genre,
             "items": [entry_of(t) for t in items]}
            for (title, genre, items) in sections
        ],
    }, catalog


def main(argv):
    catalog_path = argv[1] if len(argv) > 1 else "catalogo.json"
    out_path = argv[2] if len(argv) > 2 else "home.json"
    with open(catalog_path, encoding="utf-8") as f:
        arr = json.load(f)
    home, catalog = build_home(arr)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(home, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print("home.json: catalogo=%d parseados=%d hero=%d filas=%s" % (
        home["catalog_count"], len(catalog), len(home["hero"]),
        ", ".join("%s:%d" % (r["title"], len(r["items"]))
                  for r in home["rows"])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
