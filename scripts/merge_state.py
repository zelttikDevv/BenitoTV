#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fusiona los fragmentos de _scrape_state.json que produce cada job
del workflow por partes (v1.7.8) en el estado único que se commitea.

Problema: cada job arranca del estado commiteado y solo actualiza
SUS claves; si la publicación tomara el estado de un solo job, se
perderían los avances de los demás. (Y el scraper de YetiPelis,
antes de su arreglo en v1.7.8, borraba directamente las claves
ajenas al guardar.)

Regla: por CLAVE, manda el fragmento del job DUEÑO de esa clave
(si el job corrió y dejó fragmento); si no, queda el valor base.
Cada fragmento ya trae el base + sus actualizaciones, así que
tomarlo entero es correcto (las claves solo crecen, salvo
`failed`/`failed_cineflix`, que el dueño limpia al reintentar:
tomar el fragmento del dueño evita resucitar fallidas ya
arregladas, cosa que una unión ingenua sí haría).

Las claves de CineFlix (fetched_cineflix / failed_cineflix) se
reparten POR SECCIÓN (prefijo peliculas:/series:/animes/): de cada
sección manda su fragmento; sin fragmento de esa sección, manda el
base. Las claves "detail:cf-<tipo>-N" se atribuyen por el catálogo
CineFlix (--cineflix, opcional) o, sin él, por el fragmento que
las contenga; las del base sin dueño conocido se descartan con
aviso (el título conserva sus datos de listado; su ficha se
completará con CINEFLIX_REFRESH_DETAIL=1 o al reintentarse).

Claves desconocidas: se conserva el valor base (y se avisa si un
fragmento trae una clave nueva que no está en el base).

Uso:
  python3 scripts/merge_state.py --base _scrape_state.json \
      --yp artifacts/yetipelis/_scrape_state.json \
      --cf-peliculas artifacts/cineflix-peliculas/_scrape_state.json \
      --cf-series artifacts/cineflix-series/_scrape_state.json \
      --cf-animes artifacts/cineflix-animes/_scrape_state.json \
      --map artifacts/cineflix-mapped/_scrape_state.json \
      --enrich-tmdb artifacts/enriched-tmdb/state-tmdb.json \
      --enrich-omdb artifacts/enriched-omdb/state-omdb.json \
      --enrich-trakt artifacts/enriched-trakt/state-trakt.json \
      [--cineflix catalogo-cineflix.json] --out _scrape_state.json
Cada --* es opcional (fragmento ausente = ese job no dejó estado).
Sale 0 siempre que el base sea un dict válido; con base inválido
sale 2 (la publicación debe NO commitear entonces).
"""

import argparse
import json
import os
import sys

# Clave de estado -> job dueño (nombre del argumento --*).
OWNERS = {
    "fetched": "yp",
    "failed": "yp",
    "enriched": "yp",
    "tmdb_cineflix": "map",
    "tmdb_cineflix_unmapped": "map",
    "enriched_tmdb": "enrich-tmdb",
    "enriched_omdb": "enrich-omdb",
    "enriched_trakt": "enrich-trakt",
}

# Claves de CineFlix repartidas por sección (prefijo de la entrada).
SECTIONS = ("peliculas", "series", "animes")
SECTION_FRAG = {
    "peliculas": "cf-peliculas",
    "series": "cf-series",
    "animes": "cf-animes",
}
CINEFLIX_KEYS = ("fetched_cineflix", "failed_cineflix")


def load_dict(path):
    """JSON dict de un archivo, o {} si no existe / es inválido."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def load_list(path):
    """JSON lista de un archivo, o [] si no existe / es inválido."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def section_of(entry):
    """Sección de una entrada de fetched/failed_cineflix por su
    prefijo ("peliculas:skip=0", "series:skip=100",
    "peliculas/?skip=0..."), o None si no tiene prefijo."""
    for s in SECTIONS:
        if entry.startswith(s + ":") or entry.startswith(s + "/"):
            return s
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--yp")
    ap.add_argument("--cf-peliculas")
    ap.add_argument("--cf-series")
    ap.add_argument("--cf-animes")
    ap.add_argument("--map")
    ap.add_argument("--enrich-tmdb")
    ap.add_argument("--enrich-omdb")
    ap.add_argument("--enrich-trakt")
    ap.add_argument("--cineflix")
    args = ap.parse_args()

    base = load_dict(args.base)
    if not isinstance(base, dict):
        print("merge_state: base inválido (%s)" % args.base)
        return 2

    frags = {}
    for name in ("yp", "cf-peliculas", "cf-series", "cf-animes",
                 "map", "enrich-tmdb", "enrich-omdb", "enrich-trakt"):
        path = getattr(args, name.replace("-", "_"))
        if path and os.path.exists(path):
            frags[name] = load_dict(path)

    # Atribución detail:cf-<tipo>-N -> sección, vía el catálogo CineFlix.
    cf_tipo = {}
    if args.cineflix:
        for e in load_list(args.cineflix):
            cf_id = str(e.get("id") or "")
            tipo = e.get("tipo") or ""
            if cf_id.startswith("cf-") and tipo in (
                    "pelicula", "serie", "anime"):
                cf_tipo[cf_id] = {"pelicula": "peliculas",
                                  "serie": "series",
                                  "anime": "animes"}[tipo]

    def detail_section(entry):
        """Sección de una clave "detail:cf-N" por el catálogo, o
        None si no se puede atribuir."""
        if not entry.startswith("detail:"):
            return None
        return cf_tipo.get(entry[len("detail:"):])

    merged = {}
    notes = []

    # --- claves con dueño único: manda su fragmento, si no el base.
    for key, owner in OWNERS.items():
        if owner in frags and key in frags[owner]:
            merged[key] = frags[owner][key]
        elif key in base:
            merged[key] = base[key]
        # Si ni el base ni el fragmento la traen, no se crea.

    # --- claves CineFlix: partición por sección. Solo los
    # fragmentos de SECCIÓN mandan aquí: los demás (yp, map,
    # enrich) solo arrastran el valor base sin tocarlo, así que
    # contarlos como fuente resucitaría fallidas ya arregladas. ---
    for key in CINEFLIX_KEYS:
        base_list = base.get(key, [])
        if not isinstance(base_list, list):
            base_list = []
        section_frags = {SECTION_FRAG[s]: frags[SECTION_FRAG[s]]
                         for s in SECTIONS
                         if SECTION_FRAG[s] in frags}
        frag_lists = {n: f.get(key, []) for n, f in
                      section_frags.items()
                      if isinstance(f.get(key), list)}
        if not frag_lists:
            # Ninguna sección dejó fragmento: se conserva el base.
            merged[key] = base_list
            continue
        out = []
        seen = set()

        def add(entry):
            if entry not in seen:
                seen.add(entry)
                out.append(entry)

        # Entradas con prefijo de sección: manda el fragmento de
        # esa sección; sin él, el base.
        for entry in base_list + [e for fl in frag_lists.values()
                                  for e in fl]:
            sec = section_of(entry)
            if sec is None:
                continue
            owner = SECTION_FRAG[sec]
            source = (frag_lists.get(owner)
                      if owner in frag_lists else base_list)
            if entry in source:
                add(entry)
        # Entradas "detail:cf-<tipo>-N": atribuir por catálogo; sin
        # catálogo, por el fragmento que las contenga.
        for entry in base_list + [e for fl in frag_lists.values()
                                  for e in fl]:
            if not entry.startswith("detail:"):
                continue
            sec = detail_section(entry)
            if sec is not None:
                owner = SECTION_FRAG[sec]
                source = (frag_lists.get(owner)
                          if owner in frag_lists else base_list)
                if entry in source:
                    add(entry)
                continue
            claimed = [n for n, fl in frag_lists.items()
                       if entry in fl]
            if claimed:
                add(entry)
            else:
                notes.append(
                    "descartada %s sin dueño (base, sin fragmento "
                    "que la reclame)" % entry)
        merged[key] = sorted(out) if all(
            isinstance(e, str) for e in out) else out

    # --- resto: se conserva el base; avisar de claves nuevas. ---
    for key, value in base.items():
        if key not in merged and key not in OWNERS \
                and key not in CINEFLIX_KEYS:
            merged[key] = value
    for name, frag in frags.items():
        for key in frag:
            if key not in base and key not in OWNERS \
                    and key not in CINEFLIX_KEYS:
                notes.append("clave nueva en %s ignorada: %s"
                             % (name, key))

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1,
                  sort_keys=True)
    for key in sorted(merged):
        v = merged[key]
        n = len(v) if isinstance(v, (list, dict)) else v
        print("  %s: %s" % (key, n))
    for n in notes:
        print("  (aviso) %s" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
