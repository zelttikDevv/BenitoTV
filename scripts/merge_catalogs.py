#!/usr/bin/env python3
"""Merge catalogo.json (v2, CineFlix-sourced, TMDB ids + genres + series)
with catalogo-yetipelis.json (YetiPelis scrape: movies only, no TMDB ids,
no genres, but YetiPelis page URLs + synopsis + duration).

Dedup key: (normalized title, year). For duplicates, keep the old entry's
TMDB id + genres, and take the YetiPelis page URL + synopsis + duration
from the new entry. New-only entries get id "yp-<slug from page URL>".

Adaptado para CI (BenitoTv v1.5): las rutas son relativas a la raíz del
repo (el script vive en scripts/, la raíz es su directorio padre) y se
pueden sobreescribir con variables de entorno. En CI, OLD es el
catalogo.json del repo, que tras la primera ejecución YA es el catálogo
fusionado: el merge es idempotente para las entradas viejas (mismo
resultado si se vuelve a correr con las mismas entradas).

  BENITOTV_ROOT  raíz del repo (por defecto: padre de scripts/)
  CATALOGO_OLD   catálogo base (por defecto: <root>/catalogo.json)
  CATALOGO_NEW   scrape de YetiPelis (por defecto: <root>/catalogo-yetipelis.json)
  CATALOGO_CINEFLIX scrape de CineFlix
                 (por defecto: <root>/catalogo-cineflix.json; si el
                 archivo NO existe o es inválido, el merge se
                 comporta EXACTAMENTE como antes: solo YetiPelis)
  CATALOGO_OUT   salida (por defecto: <root>/catalogo-merged.json;
                 el workflow la copia a catalogo.json)

Dedup CineFlix (v1.7.6, multi-fuente; v1.7.8: cruce por (TMDB id,
namespace película/TV)): el cruce con CineFlix es por TMDB id
primero — con el namespace: una película y una serie pueden
compartir el mismo id numérico de TMDB (la película 1911 es "The
13th Warrior" y la serie 1911 es "Bones"), así que el cruce usa
(TMDB id, es-película) — y por (título normalizado, año, tipo)
cuando un lado no tiene TMDB id.
En un cruce, la entrada existente conserva su `url`/`watch` de
YetiPelis y SOLO se le añade `url_cineflix`; las entradas solo de
CineFlix entran con id = TMDB numérico, `url_cineflix` y SIN campo
`url`. Re-correr el merge sobre un catálogo ya fusionado es estable
(idempotente): el cruce vuelve a encontrar las mismas entradas y
repone el mismo `url_cineflix`.

Output: catalogo-merged.json (sources untouched).
"""
import json, os, re, unicodedata, collections

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("BENITOTV_ROOT") or os.path.dirname(SCRIPT_DIR)
OLD = os.environ.get("CATALOGO_OLD") or os.path.join(ROOT, "catalogo.json")
NEW = os.environ.get("CATALOGO_NEW") or os.path.join(ROOT, "catalogo-yetipelis.json")
CINEFLIX = os.environ.get("CATALOGO_CINEFLIX") or os.path.join(ROOT, "catalogo-cineflix.json")
OUT = os.environ.get("CATALOGO_OUT") or os.path.join(ROOT, "catalogo-merged.json")

def norm_title(t):
    t = unicodedata.normalize("NFKD", (t or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", t)

def slug_from_url(url):
    m = re.search(r"/movie/([a-z0-9\-]+)", url or "")
    if m:
        return "yp-" + m.group(1)
    m = re.search(r"/series/([a-z0-9\-]+)", url or "")
    if m:
        return "yp-" + m.group(1)
    return ""

def tmdb_num(e):
    """TMDB id numérico de una entrada (de `tmdb` o de `id`), o ""."""
    for f in ("tmdb", "id"):
        v = str(e.get(f) or "").strip()
        if v.isdigit():
            return v
    return ""

def is_movie(e):
    """True si la entrada es película (namespace TMDB movie);
    series y animes comparten el namespace TV."""
    return (e.get("tipo") or "") == "pelicula"

def load(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return d if isinstance(d, list) else d.get("titles", d)

old = load(OLD)
new = load(NEW)
print(f"old: {len(old)}  new: {len(new)}")

merged = {}
stats = collections.Counter()

def key_of(e):
    return (norm_title(e.get("titulo")), str(e.get("anio") or ""), (e.get("tipo") or ""))

for e in old:
    k = key_of(e)
    if not k[0]:
        continue
    merged[k] = dict(e)
    stats["old_only"] += 1

for e in new:
    k = key_of(e)
    if not k[0]:
        continue
    if k in merged:
        base = merged[k]
        # keep old id/genres; take YetiPelis page + extras from new
        for f in ("url", "watch"):
            if e.get(f):
                base[f] = e[f]
        for f in ("duracion", "sinopsis"):
            if e.get(f) and not base.get(f):
                base[f] = e[f]
        if not base.get("poster") and e.get("poster"):
            base["poster"] = e["poster"]
        # v1.6: votos — se conserva el mayor (los votos solo crecen
        # con el tiempo); la fecha acompaña al valor que gana. Las
        # entradas viejas (v2) no traen votos: se quedan sin el campo.
        nv = e.get("votos") or 0
        ov = base.get("votos") or 0
        if nv or ov:
            if nv >= ov:
                base["votos"] = nv
                if e.get("votos_updated"):
                    base["votos_updated"] = e["votos_updated"]
            else:
                base["votos"] = ov
        # v1.6.3: votos_tmdb — el conteo de TMDB (fuente distinta a
        # `votos`, no comparable: se conserva el mayor de cada uno
        # por separado); la fecha acompaña al valor que gana. Las
        # entradas viejas sin enriquecer TMDB se quedan sin el campo.
        nt = e.get("votos_tmdb") or 0
        ot = base.get("votos_tmdb") or 0
        if nt or ot:
            if nt >= ot:
                base["votos_tmdb"] = nt
                if e.get("votos_tmdb_updated"):
                    base["votos_tmdb_updated"] = e["votos_tmdb_updated"]
            else:
                base["votos_tmdb"] = ot
        # v1.7.3 (OMDb): votos_imdb — el conteo de IMDb vía OMDb
        # (fuente distinta a `votos` y `votos_tmdb`: se conserva el
        # mayor de cada uno por separado); la fecha acompaña al valor
        # que gana; rating_imdb acompaña al votos_imdb ganador. Las
        # entradas viejas sin enriquecer OMDb se quedan sin el campo.
        ni = e.get("votos_imdb") or 0
        oi = base.get("votos_imdb") or 0
        if ni or oi:
            if ni >= oi:
                base["votos_imdb"] = ni
                if e.get("votos_imdb_updated"):
                    base["votos_imdb_updated"] = e["votos_imdb_updated"]
                if e.get("rating_imdb"):
                    base["rating_imdb"] = e["rating_imdb"]
            else:
                base["votos_imdb"] = oi
        # v1.7.3 (Trakt): votos_trakt — el conteo de Trakt (fuente
        # distinta a `votos`, `votos_tmdb` y `votos_imdb`: se
        # conserva el mayor de cada uno por separado); la fecha
        # acompaña al valor que gana; rating_trakt acompaña al
        # votos_trakt ganador. Las entradas viejas sin enriquecer
        # Trakt se quedan sin el campo. (Un votos_trakt de 0 se
        # trata como ausente: para el max() de la app es lo mismo.)
        ntr = e.get("votos_trakt") or 0
        otr = base.get("votos_trakt") or 0
        if ntr or otr:
            if ntr >= otr:
                base["votos_trakt"] = ntr
                if e.get("votos_trakt_updated"):
                    base["votos_trakt_updated"] = e["votos_trakt_updated"]
                if e.get("rating_trakt"):
                    base["rating_trakt"] = e["rating_trakt"]
            else:
                base["votos_trakt"] = otr
        stats["in_both"] += 1
        stats["old_only"] -= 1
    else:
        ne = dict(e)
        ne["id"] = slug_from_url(e.get("url") or e.get("watch") or "")
        if not ne["id"]:
            ne["id"] = "yp-" + k[0] + "-" + k[1]
        merged[k] = ne
        stats["new_only"] += 1

# --- v1.7.6: cruce con CineFlix (multi-fuente) ---
# Si no hay catalogo-cineflix.json (o es inválido), este bloque no
# hace nada: el merge es EXACTAMENTE el de antes.
cf = None
if os.path.exists(CINEFLIX):
    try:
        cf = load(CINEFLIX)
        if not isinstance(cf, list):
            raise ValueError("no es una lista JSON")
    except Exception as e:
        print(f"cineflix: {CINEFLIX} inválido ({e}); se ignora")
        cf = None
if cf is None:
    print("cineflix: sin catalogo-cineflix.json; merge solo YetiPelis")
else:
    print(f"cineflix: {len(cf)} entradas")
    # Índice por (TMDB id numérico, namespace película/TV) sobre lo
    # ya fusionado; el primero gana si dos entradas compartieran
    # (id, namespace). El namespace importa: TMDB numera películas
    # y series por separado (1911 = "The 13th Warrior" como
    # película y "Bones" como serie); cruzar solo por número pegaba
    # la URL de "13 guerreros" en Bones (bug v1.7.8).
    by_tmdb = {}
    for e in merged.values():
        t = tmdb_num(e)
        if t and (t, is_movie(e)) not in by_tmdb:
            by_tmdb[(t, is_movie(e))] = e
    for e in cf:
        if not norm_title(e.get("titulo")):
            continue
        t = tmdb_num(e)
        base = by_tmdb.get((t, is_movie(e))) if t else None
        how = "tmdb" if base is not None else None
        if base is None:
            k = key_of(e)
            base = merged.get(k)
            how = "key" if base is not None else None
        if base is not None:
            # Cruce: la entrada existente conserva su url/watch de
            # YetiPelis; SOLO se añade url_cineflix (y se rellenan
            # los campos que falten, como hace el cruce YetiPelis).
            if e.get("url_cineflix"):
                base["url_cineflix"] = e["url_cineflix"]
            for f in ("poster", "backdrop"):
                if not base.get(f) and e.get(f):
                    base[f] = e[f]
            if not base.get("rating") and e.get("rating"):
                base["rating"] = e["rating"]
            for g in e.get("generos", []) or []:
                if g not in base.setdefault("generos", []):
                    base["generos"].append(g)
            # votos del sitio: mismo max-wins que en el cruce
            # YetiPelis (las tarjetas de CineFlix hoy no traen
            # votos; si algún día los traen, esto ya los cubre).
            nv = e.get("votos") or 0
            ov = base.get("votos") or 0
            if nv or ov:
                if nv >= ov:
                    base["votos"] = nv
                    if e.get("votos_updated"):
                        base["votos_updated"] = e["votos_updated"]
                else:
                    base["votos"] = ov
            stats["cf_in_both_" + how] += 1
        else:
            # Solo CineFlix: id = TMDB numérico, url_cineflix, y
            # SIN campo url/watch (la app tolera que falte url).
            ne = dict(e)
            ne.pop("url", None)
            ne.pop("watch", None)
            if t:
                ne["id"] = t
            elif not ne.get("id"):
                ne["id"] = ("cf-" + norm_title(ne.get("titulo"))
                            + "-" + str(ne.get("anio") or ""))
            merged[key_of(ne)] = ne
            if t and (t, is_movie(ne)) not in by_tmdb:
                by_tmdb[(t, is_movie(ne))] = ne
            stats["cf_only"] += 1

    # Reparar URLs mal asignadas por cruces viejos (v1.7.8): si una
    # entrada fusionada lleva un url_cineflix cuya URL pertenece hoy
    # a una entrada CineFlix mapeada de otro (TMDB id, namespace),
    # la URL se quita — el cruce de arriba ya la habrá puesto en la
    # entrada correcta. Si la entrada dueña no está mapeada, o la
    # entrada que lleva la URL tampoco, no se toca (el cruce por
    # (título, año, tipo) puede ser legítimo y no hay con qué
    # juzgarlo). Si la URL no está en los datos actuales de
    # CineFlix, se conserva (los datos pueden estar incompletos en
    # esta ejecución).
    cf_by_url = {e.get("url_cineflix"): e for e in cf
                 if e.get("url_cineflix")}
    for e in merged.values():
        u = e.get("url_cineflix")
        if not u:
            continue
        owner = cf_by_url.get(u)
        if owner is None:
            continue
        ot, et = tmdb_num(owner), tmdb_num(e)
        if not ot or not et:
            continue
        if (ot, is_movie(owner)) != (et, is_movie(e)):
            e.pop("url_cineflix", None)
            stats["cf_repaired"] += 1
    if stats.get("cf_repaired"):
        print(f"cineflix: reparadas {stats['cf_repaired']} URLs mal "
              f"asignadas")

out = list(merged.values())
# stable order: movies then series, by title
out.sort(key=lambda e: (e.get("tipo") != "pelicula", (e.get("titulo") or "").lower()))

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False)

by_type = collections.Counter(e.get("tipo") for e in out)
no_id = sum(1 for e in out if not e.get("id"))
no_genre = sum(1 for e in out if not e.get("generos"))
non_latin = sum(1 for e in out if any(ord(c) > 0x24F and not c.isdigit() and c not in " -'’.,:!?" for c in (e.get("titulo") or "")) and not all(ord(c) < 128 for c in (e.get("titulo") or "")))
print(f"merged total: {len(out)}  by type: {dict(by_type)}")
print(f"stats: {dict(stats)}")
with_cineflix = sum(1 for e in out if e.get("url_cineflix"))  # v1.7.6
print(f"with url_cineflix: {with_cineflix}")
with_votes = sum(1 for e in out if e.get("votos"))  # v1.6
with_votes_tmdb = sum(1 for e in out if e.get("votos_tmdb"))  # v1.6.3
with_votes_imdb = sum(1 for e in out if e.get("votos_imdb"))  # v1.7.3
with_votes_trakt = sum(1 for e in out if e.get("votos_trakt"))  # v1.7.3
print(f"no id: {no_id}  no genres: {no_genre}  non-latin titles: {non_latin}  with votos: {with_votes}  with votos_tmdb: {with_votes_tmdb}  with votos_imdb: {with_votes_imdb}  with votos_trakt: {with_votes_trakt}")
print("sample new-only:", next((e for e in out if str(e.get("id") or "").startswith("yp-")), None))
print("wrote", OUT)
