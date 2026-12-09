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
`duracion`, `sinopsis`. Los títulos nuevos de YetiPelis llevan id
`yp-<slug>`; los que coinciden con el catálogo viejo conservan su id TMDB.
