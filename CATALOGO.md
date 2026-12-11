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
| `catalogo-cineflix.json` | `catalogo-cineflix.json` |
| `_scrape_state.json` | `_scrape_state.json` |
| `scripts/scrape_yetipelis.py` | `scripts/scrape_yetipelis.py` |
| `scripts/scrape_cineflix.py` | `scripts/scrape_cineflix.py` |
| `scripts/map_tmdb_cineflix.py` | `scripts/map_tmdb_cineflix.py` |
| `cineflix-tmdb-review.json` | `cineflix-tmdb-review.json` |
| `scripts/merge_catalogs.py` | `scripts/merge_catalogs.py` |
| `scripts/enrich_tmdb.py` | `scripts/enrich_tmdb.py` |
| `scripts/enrich_omdb.py` | `scripts/enrich_omdb.py` |
| `scripts/enrich_trakt.py` | `scripts/enrich_trakt.py` |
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
- Usa `GITHUB_TOKEN` (el token automático del workflow) para el
  commit+push. Los enriquecimientos usan secretos opcionales del repo:
  `TMDB_API_KEY` (§5c), `OMDB_API_KEY` (§5d) y `TRAKT_CLIENT_ID`
  (§5e). Si un secreto no está, su paso se salta sin fallar y el
  catálogo sale igual.
- Pasos (v1.7.8, workflow por partes): cada parte corre en SU propio
  job en paralelo, con su propio límite de 6 h, y se pasa los archivos
  por artefactos del run: `scrape-yetipelis` → `scrape-cineflix-*`
  (películas, series y animes por separado) → `map-cineflix` (CineFlix
  → TMDB id) → `merge` → `enrich-tmdb` / `enrich-omdb` / `enrich-trakt`
  (en paralelo) → `publish` (une todo, valida y commitea solo si algo
  cambió; si no hay cambios, no hay commit y el run termina en verde).
  Antes de scrapear, cada job `scrape-cineflix-*` prepara su archivo
  de sección con `scripts/seed_cineflix_section.py`: la unión (por
  id) del `catalogo-cineflix.json` combinado del repo y la sección
  existente, para que el resume parta del archivo completo (sin
  este paso, una sección que empezara vacía quedaba en 100
  entradas — bug v1.7.8, ver §5f).
  Cada job sube su avance parcial aunque se acabe el tiempo o falle,
  así que la siguiente ejecución reanuda donde se quedó en vez de
  empezar de cero (ver §5f). Desde la v1.7.6 el scrape incluye
  CineFlix como segundo origen (ver §5f): su validación aparta el JSON
  si es inválido o vacío y el merge sigue solo con YetiPelis.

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
  (tarda lo que tarde su parte más lenta — el scrape de películas de
  CineFlix es el cuello de botella — y retoma donde quedó gracias a
  `_scrape_state.json` y a los JSON de cada origen). Se recomienda
  hacerlo de vez en cuando (p. ej. una vez al mes, o cuando se note
  que faltan géneros).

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

## 5d. Votos de IMDb vía OMDb (v1.7.3): Populares con el conteo mayor

IMDb no tiene API pública; OMDb (omdbapi.com) es la vía pública a sus
datos: una llamada devuelve `imdbVotes` (el número de votos de IMDb),
`imdbRating`, Rotten Tomatoes y Metacritic. Desde la v1.7.3, cada
ejecución del workflow **enriquece con OMDb**: por cada título
resuelve su id de IMDb (campo `imdb` guardado, TMDB `external_ids`, o
búsqueda por título+año+tipo) y guarda el conteo en el campo nuevo
`votos_imdb` (NO pisa `votos` ni `votos_tmdb`: son conteos de fuentes
distintas; la app usa el mayor de los tres) y la calificación en
`rating_imdb`. Los votos de IMDb son los más grandes de las tres
fuentes (una película popular tiene 100.000–1.000.000+ votos en IMDb,
frente a 10.000–30.000 en TMDB y 2–100 en el sitio), así que son los
que más pesan al ordenar. Ritmo: 1.000 títulos por ejecución (el
límite diario de la clave gratis), reanudable vía
`_scrape_state.json` (`enriched_omdb`); las fichas que no cargan, no
se encuentran o traen votos "N/A" no se marcan y se reintentan al día
siguiente. La clave vive como secreto del repo (`OMDB_API_KEY`); si
no está, el paso se salta sin fallar y el catálogo sale igual. OMDb
es solo metadatos: el video sigue siendo por YetiPelis. Prioridad:
títulos de 2020–2026 primero, luego el resto por valoración. OJO:
OMDb devuelve HTTP 200 incluso en fallo — un título no encontrado
viene como `{"Response":"False",...}` y hay que comprobar `Response`
antes de tocar el resto; una clave inválida es 401 y detiene el paso
sin fallar el job.

## 5e. Votos de Trakt (v1.7.3): cuarta fuente, cubre huecos de IMDb

Trakt (trakt.tv) es una comunidad de cinéfilos/seriéfilos con API
pública y gratis: `GET /movies/{imdb}/ratings` (o
`/shows/{imdb}/ratings`) devuelve la calificación de Trakt y el
número de usuarios que han puntuado el título (`votes`). Desde la
v1.7.3, cada ejecución del workflow **enriquece con Trakt** y guarda
el conteo en el campo nuevo `votos_trakt` (NO pisa `votos`,
`votos_tmdb` ni `votos_imdb`: son conteos de fuentes distintas; la
app usa el mayor de los cuatro) y la calificación en `rating_trakt`.
Los votos de Trakt son menores que los de IMDb pero mayores que los
del sitio (una película popular tiene ~50.000 votos en Trakt —
Shawshank 50.352 — frente a 3.200.000 en IMDb y 2–100 en el sitio),
así que Trakt rara vez gana el `max()`, pero cubre los títulos
donde IMDb no tiene dato (series, estrenos, cine no anglosajón).
Ritmo: 2.000 títulos por ejecución (el límite de Trakt es generoso:
1.000 llamadas cada 5 minutos), reanudable vía
`_scrape_state.json` (`enriched_trakt`); las fichas que no cargan
(404, red, JSON sin `votes`) no se marcan y se reintentan al día
siguiente. El Client ID vive como secreto del repo
(`TRAKT_CLIENT_ID`); si no está, el paso se salta sin fallar y el
catálogo sale igual. Trakt es solo metadatos: el video sigue siendo
por YetiPelis. Prioridad: títulos de 2020–2026 primero, luego el
resto por valoración. OJO: la llamada usa el id de IMDb (`tt...`),
nunca el id numérico de TMDB — un número sin prefijo colisiona con
los ids propios de Trakt y podría devolver los votos de OTRA
película; el id de IMDb se toma del campo `imdb` guardado o se
resuelve por TMDB `external_ids`, y sin él el título se salta.
Tampoco se usa `?extended=all`: esa variante devuelve las
calificaciones externas (TMDB, IMDb, RT…) en vez de los votos de
Trakt, y OMDb ya cubre IMDb/RT/Metacritic.

## 5f. CineFlix, segundo origen (v1.7.6, dominio nuevo en v1.7.7): multi-fuente

Desde la v1.7.6 el catálogo es multi-fuente: YetiPelis + CineFlix.
CineFlix complementa a YetiPelis — hay títulos donde YetiPelis no
tiene servidores directos y CineFlix sí (p. ej. Grey's Anatomy
T1:E1 y T1:E2) — y la app resuelve el video por cualquiera de las
dos fuentes.

**Dominio nuevo (v1.7.7):** el dominio viejo (cineflix.click) dejó
de responder a CI con 403 y el sitio se mudó a **cineflix.app**.
El nuevo dominio NO se scrapea por HTML: su capa de datos es una
**API JSON pública en `https://api.viewflix.app`, sin auth**, con
UA de navegador normal (verificado en vivo 2026-12-10: sin
Cloudflare, sin cookies, sin 403; el sitemap solo lista 10 URLs
estáticas y no sirve para enumerar). La API enumera el catálogo
completo con paginación `skip`/`limit` (limit=100): 8.541
películas + 1.187 series + 990 animes = 10.718 títulos.

**Qué añade:** `scripts/scrape_cineflix.py` enumera los tres
listados de la API (`/peliculas/`, `/series/`, `/animes/`) y por
cada título descarga su ficha (`/peliculas/{id}`,
`/series/{id}` + `/temporadas/{id}/capitulos` por temporada,
`/animes/{id}` + `/temporadas-anime/{id}/episodios`) y guarda
`catalogo-cineflix.json` (mismo CLI que el scraper de YetiPelis:
`python3 scripts/scrape_cineflix.py [N]`, N páginas de 100 por
listado, sin argumento = completo; el diario pasa 5). Cada entrada
lleva `id` = `cf-<tipo>-<id interno>` (el dominio nuevo NO expone
TMDB id: todo cuelga de ids internos secuenciales, y son POR TIPO:
la serie 1986 es Grey's Anatomy y la película 1986 es "Verano del
84"; sin el tipo en el id, una colisionaba con la otra y la serie
no entraba nunca al catálogo — bug v1.7.8), `titulo` (en español,
sin el año que la API pega al título), `anio`, `tipo`
(`pelicula`/`serie`/`anime`), `generos` (en español), `poster`
(`imagen_portada` / `imagen_url`), `backdrop` (`imagen_url` si
difiere del póster), `sinopsis`, `actores` (para el desempate del
mapeo TMDB), `temporadas` y `episodios` (series/animes; los embeds
de cada episodio NO se descargan en el listado: los resuelve la
app al reproducir) y `url_cineflix` = la URL de la ficha en el
sitio (`https://cineflix.app/info/<id>/<slug>-<anio>` para
películas, `https://cineflix.app/info/serie/<id>/...` para series,
`https://cineflix.app/info/anime/<id>/...` para animes). Las
fichas solo se descargan para títulos nuevos (salvo
`CINEFLIX_REFRESH_DETAIL=1`); cada página del listado se vuelve a
pedir siempre y los títulos ya guardados se saltan por id (antes
las páginas 1+ ya marcadas se saltaban y, si el archivo de sección
empezaba vacío, sus títulos no llegaban nunca — bug v1.7.8). El
progreso vive en `_scrape_state.json` (`fetched_cineflix` /
`failed_cineflix`).
Las tarjetas no traen votos: los votos siguen llegando por
TMDB/OMDb/Trakt (§5c–§5e).

**Mapeo a TMDB (v1.7.7):** como el dominio nuevo no trae TMDB id,
`scripts/map_tmdb_cineflix.py` resuelve cada entrada a su TMDB id
por búsqueda en la API de TMDB (misma clave `TMDB_API_KEY` que
§5c; sin clave el paso se salta sin fallar y sin cambios) y lo
guarda en el campo `tmdb` de la entrada. La aceptación es
ESTRICTA: título normalizado exacto + año exacto + tipo correcto
(es-MX), luego año ±1, luego reintento en en-US; varios candidatos
se desempatan por solape de géneros y luego de reparto. Si sigue
ambiguo o no hay candidato, la entrada queda SIN mapear (conserva
su id `cf-...`) y se apunta en `cineflix-tmdb-review.json` (cola
de revisión manual) — nunca se fuerza un id dudoso. Los mapeos
aceptados se cachean en `_scrape_state.json` (`tmdb_cineflix`,
por id interno; los sin mapear en `tmdb_cineflix_unmapped`, que
no se reintentan salvo `CINEFLIX_MAP_REMAP=1`), así cada ejecución
solo mapea títulos nuevos (500 por ejecución por defecto). El
workflow corre el mapeo entre el scrape de CineFlix y el merge.

**Cruce (TMDB primero, con namespace película/TV):**
`merge_catalogs.py` cruza cada entrada de CineFlix con el catálogo
fusionado por (TMDB id numérico, es-película) cuando ambos lados
lo tienen (campo `tmdb` o `id`), y por (título normalizado, año,
tipo) cuando a un lado le falta. El namespace importa: TMDB numera
películas y series por separado (la película 1911 es "The 13th
Warrior" y la serie 1911 es "Bones"); cruzar solo por número pegaba
la URL de "13 guerreros" en Bones (bug v1.7.8). Además el merge
repara URLs mal asignadas por cruces viejos: si una entrada lleva
un `url_cineflix` cuya URL pertenece hoy a una entrada CineFlix
mapeada de otro (TMDB id, namespace), la URL se quita (el cruce ya
la puso en la entrada correcta); si la dueña no está mapeada o la
URL no está en los datos actuales, se conserva. En un cruce, la
entrada existente conserva su `url`/`watch` de YetiPelis y SOLO se
le añade `url_cineflix`; las entradas solo de CineFlix entran con
id = TMDB numérico si están mapeadas (o con su id `cf-...` si no),
`url_cineflix` y SIN campo `url` (la app tolera que falte). Si la
entrada de CineFlix trae `votos`, se aplica el mismo max-wins
que en el cruce YetiPelis. Re-correr el merge sobre un catálogo ya
fusionado es estable (idempotente).

**Si CineFlix falla:** la API es pública y sin reto observado,
pero el scraper reintenta cada petición con backoff (3 intentos;
un 429 espera 30 s y reintenta una vez) y registra las fallidas en
`_scrape_state.json` para reintentarlas al día siguiente. Si un
listado falla por completo, el script NO borra el
`catalogo-cineflix.json` anterior y el workflow valida el JSON: si
es inválido o vacío, lo aparta (`catalogo-cineflix.json.bad`) y el
merge sigue solo con YetiPelis — el catálogo se publica igual y el
job termina en verde. CineFlix nunca bloquea la publicación.

## 6. Si algo falla

- Si YetiPelis está caído o pone un reto de Cloudflare, el job **no falla**:
  se conserva el catálogo publicado y simplemente no hay commit ese día.
  Al día siguiente se reintenta solo (las páginas fallidas quedan en
  `_scrape_state.json` y se reintentan).
- Si CineFlix está caído o su API falla, el catálogo se publica
  igual solo con YetiPelis (ver §5f): se reutiliza el
  `catalogo-cineflix.json` anterior si lo hay, y si el JSON sale
  inválido o vacío se aparta y el merge lo ignora. El job no falla
  por CineFlix.
- Si un job sale en rojo, revisar el log del paso que falló en la pestaña
  Actions. El catálogo publicado nunca se rompe por un fallo: solo se
  publica lo que el paso de validación comprueba como JSON válido y no vacío.

## 7. Estructura del catálogo

Cada entrada de `catalogo.json` tiene: `id`, `tipo` (`pelicula`/`serie`),
`titulo`, `anio`, `rating`, `generos`, `poster`, `backdrop`, `url`, `watch`,
`duracion`, `sinopsis` y, desde la v1.6, `votos` (nº de votos del sitio)
y `votos_updated` (fecha del enriquecimiento) cuando el título ya fue
enriquecido; desde la v1.6.3, `votos_tmdb` (nº de votos de TMDB) y
`votos_tmdb_updated` cuando el título ya fue enriquecido con TMDB;
desde la v1.7.3, `votos_imdb` (nº de votos de IMDb vía OMDb),
`rating_imdb` (calificación de IMDb, 1 decimal),
`votos_imdb_updated` y `imdb` (id de IMDb, `tt...`) cuando el título
ya fue enriquecido con OMDb; desde la v1.7.3, `votos_trakt` (nº de
votos de Trakt), `rating_trakt` (calificación de Trakt, 1 decimal)
y `votos_trakt_updated` cuando el título ya fue enriquecido con
Trakt. El progreso de cada enriquecimiento vive
en `_scrape_state.json`: `enriched` (votos del sitio), `enriched_tmdb`,
`enriched_omdb` y `enriched_trakt`. Los títulos nuevos de YetiPelis llevan id
`yp-<slug>`; los que coinciden con el catálogo viejo conservan su id
TMDB. Desde la v1.7.6, las entradas con fuente CineFlix llevan además
`url_cineflix` (la URL de la ficha en cineflix.app); las entradas solo de
CineFlix llevan id = TMDB numérico si están mapeadas (campo `tmdb`) o
id `cf-<tipo>-<interno>` si no, y NO llevan campo `url`. El progreso
del scrape de CineFlix vive también en `_scrape_state.json`:
`fetched_cineflix` (páginas de listado ya descargadas) y
`failed_cineflix` (páginas fallidas, a reintentar); el del mapeo
TMDB, en `tmdb_cineflix` (mapeos aceptados) y
`tmdb_cineflix_unmapped` (sin mapear), y la cola de revisión en
`cineflix-tmdb-review.json`.

## 8. Nota para la app (v1.7.3) — ESPECIFICACIÓN, no implementada aquí

La app debe leer los campos nuevos de OMDb (`votos_imdb`,
`rating_imdb`, `imdb`) y de Trakt (`votos_trakt`, `rating_trakt`)
en `YetiApi.parseCatalog`, igual que ya lee `votos_tmdb`:

1. **`effectiveVotes` pasa a ser el mayor de CUATRO fuentes:**
   `max(votos, votos_tmdb, votos_imdb, votos_trakt)`. Los votos de
   IMDb son los más grandes (una popular tiene 100.000–1.000.000+),
   así que en la práctica `effectiveVotes` será casi siempre el
   conteo de IMDb cuando exista. Los votos de Trakt son menores
   (una popular tiene ~50.000 — Shawshank 50.352 — frente a
   3.235.958 en IMDb), así que Trakt rara vez gana el `max()`,
   pero cubre los títulos donde IMDb no tiene dato (series,
   estrenos, cine no anglosajón): ahí `votos_trakt` es el que
   evita que el título caiga al nivel E. `rating` (la calificación
   que se muestra) NO cambia: sigue siendo la del sitio/TMDB;
   `rating_imdb` y `rating_trakt` son solo datos extra (no se
   muestran por ahora).
2. **Recalibrar los niveles de votos (v1.7.2) para la escala IMDb.**
   Los niveles actuales (A ≥500, B ≥100, C ≥10, D 1–9, E 0) se
   saturarían: con datos IMDb, casi cualquier película conocida tiene
   más de 500 votos y caería en A, con lo que el nivel dejaría de
   distinguir nada. Propuesta (escala logarítmica, un orden de
   magnitud por nivel, igual que ahora):
   - **A ≥100.000** — superpopulares (blockbusters; p. ej. Shawshank
     tiene 3.235.958 votos IMDb).
   - **B ≥10.000** — populares (una película conocida típica).
   - **C ≥1.000** — conocidas (tienen tracción real).
   - **D ≥100** — algo de tracción.
   - **E <100** — pocos votos: la calificación no es de fiar (un 9.5
     con 2 votos sigue sin valer; esto es lo que pedía Bryan).
   Razonamiento: IMDb es ~100× TMDB en votos (popular TMDB 10.000–
   30.000 ≈ IMDb 100.000–1.000.000), así que los umbrales se mueven
   ~100× respecto a los actuales y la escalera 10× entre niveles se
   mantiene. Un título que solo tenga votos del sitio o de TMDB (sin
   IMDb aún) se clasifica con los mismos umbrales: p. ej. Wildwood
   (109 votos del sitio, 0 TMDB, 0 IMDb) caería en D hasta que llegue
   su dato IMDb — correcto, porque 109 votos no son "muchos" en
   escala IMDb. El orden dentro de cada nivel sigue siendo año DESC,
   luego puntuación, como en v1.7.1/v1.7.2.
3. **Populares:** las barras de elegibilidad (2026 ≥100, resto ≥500)
   también deben recalibrarse en la misma proporción, o mejor:
   usar los niveles — elegible = nivel A o B (≥10.000 votos
   efectivos). Lo decide el build de la app (v1.7.3), no la nube.
4. **No romper nada:** `votos_imdb` / `votos_trakt` ausentes = 0
   (títulos sin enriquecer OMDb/Trakt se comportan como hoy); el
   parseo debe tolerar que los campos no existan, como ya hace
   con `votos_tmdb`.
