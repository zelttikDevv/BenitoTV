#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Aplica los 3 enriquecimientos paralelos (v1.7.8) sobre el catálogo
fusionado y produce el catalogo.json final que se publica.

Cada job de enriquecimiento corre sobre SU copia del catálogo
fusionado y solo toca SUS campos:
  - TMDB:  votos_tmdb, votos_tmdb_updated; y rellena generos /
    poster / sinopsis / rating SOLO si faltan (igual que
    apply_tmdb en enrich_tmdb.py).
  - OMDb:  votos_imdb, votos_imdb_updated, rating_imdb, imdb.
  - Trakt: votos_trakt, votos_trakt_updated, rating_trakt; imdb
    solo si falta (OMDb manda: resuelve por la misma vía, pero si
    discrepan se queda el de OMDb).

Como los 3 parten del mismo fusionado, la fusión es: base = la
salida de TMDB si existe, si no el fusionado; encima los campos
de OMDb; encima los de Trakt. (La salida de TMDB ya trae los
rellenos de generos/poster/sinopsis/rating, así que no hay que
repetir esa lógica aquí.) Entradas que solo existan en un
enriquecido (artefacto viejo o de otra ejecución) se ignoran con
aviso; el orden del fusionado se conserva. Si falta el fusionado
o sale vacío, sale 2 (la publicación debe NO commitear entonces).

Uso:
  python3 scripts/merge_enrichments.py \
      --base catalogo-merged.json \
      [--tmdb catalogo-enriched-tmdb.json] \
      [--omdb catalogo-enriched-omdb.json] \
      [--trakt catalogo-enriched-trakt.json] \
      --out catalogo.json
Cada --* es opcional (job de enriquecimiento ausente o saltado =
ese campo queda como estaba en el fusionado).
"""

import argparse
import json
import re
import sys
import unicodedata


def norm_title(t):
    # Misma normalización que merge_catalogs.key_of.
    t = unicodedata.normalize("NFKD", (t or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", t)


def key_of(e):
    return (norm_title(e.get("titulo")), str(e.get("anio") or ""),
            (e.get("tipo") or ""))


def load_list(path):
    """JSON lista de un archivo, o None si no existe / es inválido."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else None
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tmdb")
    ap.add_argument("--omdb")
    ap.add_argument("--trakt")
    args = ap.parse_args()

    base = load_list(args.base)
    if not base:
        print("merge_enrichments: fusionado ausente o vacío (%s)"
              % args.base)
        return 2

    # Índice del fusionado; la salida conserva su orden.
    by_key = {}
    for e in base:
        k = key_of(e)
        if k[0] and k not in by_key:
            by_key[k] = e

    # Base de trabajo: la salida de TMDB si existe (ya trae sus
    # rellenos), si no el fusionado tal cual. Se copia para no
    # tocar el archivo de entrada.
    tmdb_list = load_list(args.tmdb) if args.tmdb else None
    if tmdb_list:
        work = {}
        for e in tmdb_list:
            k = key_of(e)
            if k[0] and k not in work:
                work[k] = dict(e)
        extra = [k for k in work if k not in by_key]
        if extra:
            print("  (aviso) %d entradas de TMDB no están en el "
                  "fusionado; se ignoran" % len(extra))
        for k, e in by_key.items():
            if k not in work:
                work[k] = dict(e)
                print("  (aviso) %s sin contraparte TMDB; se queda "
                      "como en el fusionado" % (k,))
        out_list = [work[key_of(e)] for e in base]
    else:
        out_list = [dict(e) for e in base]
        if args.tmdb:
            print("  (aviso) sin salida TMDB válida; votos_tmdb "
                  "quedan como en el fusionado")

    def overlay(path, fields, label, imdb_last=False):
        """Copia `fields` de cada entrada del archivo `path` sobre
        la salida, por clave (título, año, tipo). Con
        imdb_last=True el campo `imdb` solo se rellena si falta."""
        data = load_list(path) if path else None
        if not data:
            if path:
                print("  (aviso) sin salida %s válida; esos campos "
                      "quedan como estaban" % label)
            return 0
        n = 0
        index = {}
        for e in data:
            k = key_of(e)
            if k[0] and k not in index:
                index[k] = e
        for e in out_list:
            src = index.get(key_of(e))
            if src is None:
                continue
            for f in fields:
                if f == "imdb" and imdb_last and e.get("imdb"):
                    continue
                if src.get(f) not in (None, ""):
                    if e.get(f) != src.get(f):
                        e[f] = src[f]
                        n += 1
        extra = [k for k in index if k not in by_key]
        if extra:
            print("  (aviso) %d entradas de %s no están en el "
                  "fusionado; se ignoran" % (len(extra), label))
        return n

    overlay(args.omdb,
            ("votos_imdb", "votos_imdb_updated", "rating_imdb", "imdb"),
            "OMDb")
    overlay(args.trakt,
            ("votos_trakt", "votos_trakt_updated", "rating_trakt",
             "imdb"),
            "Trakt", imdb_last=True)

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out_list, f, ensure_ascii=False)
    counts = {f: sum(1 for e in out_list if e.get(f))
              for f in ("votos_tmdb", "votos_imdb", "votos_trakt",
                        "url_cineflix")}
    print("merge_enrichments: %d títulos -> %s" % (len(out_list),
                                                   args.out))
    print("  con votos_tmdb: %(votos_tmdb)d  con votos_imdb: "
          "%(votos_imdb)d  con votos_trakt: %(votos_trakt)d  con "
          "url_cineflix: %(url_cineflix)d" % counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
