#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prepara el archivo de sección de CineFlix antes del scrape
(v1.7.8, workflow por partes).

Cada job scrape-cineflix-* trabaja sobre SU archivo de sección
(catalogo-cineflix-peliculas.json, -series.json o -animes.json).
El scraper reanuda desde ese archivo: los títulos ya guardados no
vuelven a descargar su ficha. Pero si el archivo de sección
empieza vacío o incompleto — como pasó en la primera ejecución
del workflow por partes, donde cada sección quedó en 100 entradas
(solo la página 0, porque las páginas 1+ se saltaban por estar en
`fetched_cineflix`) — el scrape no puede completarlo solo: los
títulos de las páginas 1+ no vuelven a aparecer en las primeras
páginas del listado.

Por eso este paso construye la sección como la UNIÓN (por id) de:
  (a) las entradas de ese tipo del catalogo-cineflix.json
      combinado comprometido en el repo (el archivo completo de
      la ejecución anterior), y
  (b) el archivo de sección existente, si lo hay.
En conflicto gana la entrada que tenga `tmdb` relleno; si ambas
lo tienen (o ninguna), gana la de (b) — la más reciente.

También normaliza ids viejos "cf-<n>" a "cf-<tipo>-<n>" (los ids
internos de CineFlix son por tipo: la película 1986 y la serie
1986 son títulos distintos; v1.7.8).

Si no existe ni el combinado ni la sección, no hace nada (el
scrape parte de cero, como antes). No toca el estado
(_scrape_state.json) ni el archivo combinado.

Uso:
  python3 scripts/seed_cineflix_section.py <combinado> <seccion> <tipo>
  tipo: peliculas | series | animes
"""
import json, os, sys

TIPO_SING = {"peliculas": "pelicula", "series": "serie",
             "animes": "anime"}


def load_list(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return []
    return d if isinstance(d, list) else []


def norm_id(entry, tipo_sing):
    """Id viejo "cf-<n>" -> "cf-<tipo>-<n>"; los nuevos ya vienen así."""
    cid = str(entry.get("id") or "")
    if cid.startswith("cf-") and cid[3:].isdigit():
        return "cf-%s-%s" % (tipo_sing, cid[3:])
    return cid


def main():
    if len(sys.argv) != 4:
        print("uso: seed_cineflix_section.py <combinado> <seccion> <tipo>")
        return 2
    combined_path, section_path, tipo_api = sys.argv[1:4]
    tipo_sing = TIPO_SING.get(tipo_api)
    if tipo_sing is None:
        print("tipo desconocido: %s (peliculas|series|animes)" % tipo_api)
        return 2

    out = {}
    n_comb = 0
    for e in load_list(combined_path):
        if str(e.get("tipo") or "") != tipo_sing:
            continue
        cid = norm_id(e, tipo_sing)
        if not cid:
            continue
        e = dict(e)
        e["id"] = cid
        out[cid] = e
        n_comb += 1
    n_sec = 0
    for e in load_list(section_path):
        if str(e.get("tipo") or "") != tipo_sing:
            continue
        cid = norm_id(e, tipo_sing)
        if not cid:
            continue
        e = dict(e)
        e["id"] = cid
        old = out.get(cid)
        if old is None:
            out[cid] = e
        elif old.get("tmdb") and not e.get("tmdb"):
            # La del combinado ya está mapeada; la de la sección
            # no: se conserva la mapeada.
            pass
        else:
            # La de la sección trae tmdb, o ninguna lo trae: gana
            # la sección (más reciente).
            out[cid] = e
        n_sec += 1

    entries = sorted(out.values(),
                     key=lambda c: (c["tipo"], c["titulo"]))
    if not entries:
        print("seed %s: sin datos (ni combinado ni sección); "
              "no se escribe nada" % tipo_api)
        return 0
    with open(section_path, "w", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False, indent=1)
    print("seed %s: combinado %d + sección %d -> %d entradas en %s"
          % (tipo_api, n_comb, n_sec, len(entries), section_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
