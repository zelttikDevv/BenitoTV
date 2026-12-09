# BenitoTv — catálogo en la nube (v1.5)

Este repo publica el catálogo que descarga la app BenitoTv. Un workflow de
GitHub Actions lo actualiza a diario scrapeando los listados de YetiPelis
y fusionándolos con el catálogo ya publicado.

**URL que lee la app:**

```
https://raw.githubusercontent.com/zelttikDevv/BenitoTv/main/catalogo.json
```

## 1. Crear el repo (lo hace Bryan, a mano)

El repo público **`BenitoTv`** en la cuenta `zelttikDevv` hay que crearlo
manualmente en GitHub (vacío, rama por defecto `main`). Nosotros no podemos
crear repos desde aquí.

## 2. Archivos a subir y dónde

Subir **todo el contenido de esta carpeta** a la raíz del repo, respetando
las rutas:

| Archivo local | Ruta en el repo |
|---|---|
| `catalogo.json` | `catalogo.json` |
| `catalogo-yetipelis.json` | `catalogo-yetipelis.json` |
| `_scrape_state.json` | `_scrape_state.json` |
| `scripts/scrape_yetipelis.py` | `scripts/scrape_yetipelis.py` |
| `scripts/merge_catalogs.py` | `scripts/merge_catalogs.py` |
| `requirements.txt` | `requirements.txt` |
| `.github/workflows/catalog.yml` | `.github/workflows/catalog.yml` |
| `README.md` (este archivo) | `README.md` |

El `catalogo.json` inicial es el catálogo fusionado actual (14 775 títulos,
el mismo que lleva la app v1.4.2 empaquetado), así el primer catálogo
publicado en la nube coincide con el de la app.

`catalogo-merged.json` **no** se sube: lo genera el workflow en cada
ejecución y lo copia a `catalogo.json`.

## 3. Cómo funciona el workflow

- **Diario, 06:00 UTC** (`cron: "0 6 * * *"`), sin tocar nada.
- **Manual:** pestaña **Actions** → workflow **"Actualizar catálogo"** →
  **Run workflow**. Ahí se puede activar la opción **"Scrape completo"**
  (ver §5).
- Usa solo `GITHUB_TOKEN` (el token automático del workflow). **No hacen
  falta secretos.**
- Pasos: scrape incremental → validar → fusionar → copiar a
  `catalogo.json` → commit + push **solo si algo cambió** (si no hay
  cambios, no hay commit y el job termina en verde).

## 4. Cómo comprobar que una ejecución funcionó

1. **Actions** → workflow "Actualizar catálogo" → última ejecución en verde.
   En los logs se ven los conteos: `scrape OK: N títulos` y
   `catalogo.json: N títulos`.
2. **Historial de commits** (pestaña **Code**): debe aparecer un commit
   `Actualizar catálogo YYYY-MM-DD` los días que hubo títulos nuevos. Los
   días sin novedades no hay commit (es normal).
3. **Comprobar la URL publicada:** abrir en el navegador
   `https://raw.githubusercontent.com/zelttikDevv/BenitoTv/main/catalogo.json`
   — debe descargar el JSON actualizado.

## 5. Incremental diario vs. scrape completo

- **Diario (incremental):** solo las 5 primeras páginas de cada listado
  (`/movies`, `/series` y cada género). Los listados van de *newest-first*,
  así los títulos nuevos aparecen en la página 1, que se re-descarga
  siempre. Es rápido y cabe en la cuota gratuita de Actions.
- **Limitación:** los géneros de los títulos **nuevos** solo se asignan si
  el título aparece en las 5 primeras páginas de su género. Los títulos
  nuevos que queden sin género se completan en un **scrape completo**.
- **Scrape completo (manual):** Actions → "Actualizar catálogo" → Run
  workflow → marcar **"Scrape completo"**. Recorre TODAS las páginas
  (~1 hora; retoma donde quedó gracias a `_scrape_state.json`). Se
  recomienda hacerlo de vez en cuando (p. ej. una vez al mes, o cuando se
  note que faltan géneros).

## 5b. Votos (v1.6): la fila Populares

Las tarjetas del listado solo traen la calificación, no los votos — por
eso un 9.2 con 3 votos podía encabezar Populares. Desde la v1.6, cada
ejecución del workflow **enriquece votos**: descarga la ficha de unos
300 títulos y guarda `votos` (JSON-LD `aggregateRating.ratingCount`,
el mismo dato que muestra la ficha en la app). Prioridad: estrenos de
la ejecución primero, luego los títulos con TMDB (catálogo
establecido), luego el resto por valoración. El progreso persiste en
`_scrape_state.json` (`enriched`): cada día avanzan ~300 fichas y el
catálogo converge en días. La app (v1.6+) solo pone en Populares los
títulos con **500+ votos** (o **100+** si son del año en curso, 2026);
los títulos sin votos siguen navegables en el resto de filas, pestañas
y búsqueda. Los títulos en escritura no latina no se enriquecen (el
merge los descarta igualmente).

## 5c. Votos de TMDB (v1.6.3): Populares con el conteo global

TMDB (themoviedb.org) tiene una API pública y gratis que devuelve el
número de votos de cada título (`vote_count`). Desde la v1.6.3, cada
ejecución del workflow **enriquece con TMDB**: por cada título con
TMDB id (8.295 en el catálogo) consulta `GET /3/movie/{id}` o
`GET /3/tv/{id}` con `language=es-MX` y guarda el conteo en el campo
nuevo `votos_tmdb` (NO pisa `votos`: son conteos de fuentes distintas;
la app usa el mayor de los dos). Además rellena `generos`, `poster`,
`sinopsis` y `rating` solo si faltan. Ritmo: 500 títulos por ejecución
(~3 peticiones/s, muy por debajo del límite de TMDB), reanudable vía
`_scrape_state.json` (`enriched_tmdb`); las fichas que no cargan no se
marcan y se reintentan al día siguiente. La clave vive como secreto
del repo (`TMDB_API_KEY`); si no está, el paso se salta sin fallar y
el catálogo sale igual. TMDB es solo metadatos: el video sigue siendo
por YetiPelis. Prioridad: títulos de 2020–2026 primero (los únicos
que pueden entrar en Populares), luego el resto por valoración.

## 6. Si algo falla

- Si YetiPelis está caído o pone un reto de Cloudflare, el job **no falla**:
  se conserva el catálogo publicado y simplemente no hay commit ese día.
  Al día siguiente se reintenta solo (las páginas fallidas quedan en
  `_scrape_state.json` y se reintentan).
- Si un job sale en rojo, revisar el log del paso que falló en la pestaña
  Actions. El catálogo publicado nunca se rompe por un fallo: solo se
  publica lo que el paso de validación comprueba como JSON válido y no vacío.

## 7. Estructura del catálogo

Cada entrada de `catalogo.json` tiene: `id`, `tipo` (`pelicula`/`serie`),
`titulo`, `anio`, `rating`, `generos`, `poster`, `backdrop`, `url`, `watch`,
`duracion`, `sinopsis` y, desde la v1.6, `votos` (nº de votos del sitio)
y `votos_updated` (fecha del enriquecimiento) cuando el título ya fue
enriquecido; desde la v1.6.3, `votos_tmdb` (nº de votos de TMDB) y
`votos_tmdb_updated` cuando el título ya fue enriquecido con TMDB. Los
títulos nuevos de YetiPelis llevan id `yp-<slug>`; los
que coinciden con el catálogo viejo conservan su id TMDB.
