# BenitoTv

App nativa para Fire TV Stick y Android TV: busca películas y series y las
reproduce sin navegador, con una interfaz ligera pensada para el control
remoto.

> Hecha para revivir sticks viejos: funciona en un Fire TV Stick 2ª gen
> (Fire OS 5.2.9.5, Android 5.1) con apenas ~1 GB de RAM.

## Qué hace

- **Buscar** cualquier película o serie por nombre, con póster y año.
- **Reproducir** en el reproductor nativo (ExoPlayer), con audio en español
  latino cuando el servidor lo trae y subtítulos en español.
- **Idioma preferido** en Configuración: Auto (prefiere Latino), Latino,
  Castellano, Subtitulado o Inglés. La app elige el mejor servidor
  disponible para ese idioma; si un servidor se ve mal (CAM) o no tiene tu
  idioma, cambias a otro sin salir del video.
- **Ajustar la pantalla**: 5 modos de escalado (16:9, Original, Ajustar,
  Llenar, Fullscreen) para que el video nunca se vea estirado.
- **Audio y subtítulos**: panel para elegir la pista de audio (Español
  Latino y Español España por separado, Inglés, etc.) y activar o apagar
  los subtítulos con su idioma.

## Requisitos

- Fire TV Stick 2ª gen (o cualquier Android TV / Fire TV) con Android 5.1
  o superior.
- Depuración ADB activada en el stick para instalar la app.
- Conexión a internet (la app resuelve el video en el momento; nada queda
  guardado).

## Instalación (por ADB, desde el teléfono con Termux)

```bash
adb connect 192.168.1.69:5555
adb devices
adb install BenitoTv-v1.5.apk
```

Si el paso 1 falla, revisa la IP actual del stick en
Ajustes > Dispositivo > Acerca de > Red y usa esa IP en vez de
`192.168.1.69`. Confirma que la depuración ADB sigue activada y acepta
la autorización en la TV si te la pide. Cuando termines, puedes apagar
la depuración ADB en Ajustes > Dispositivo > Opciones de desarrollador.

La app se instala como actualización sobre las versiones anteriores
(mismo paquete `com.benito.cineflix`, misma firma): no hay que
desinstalar nada.

## Uso

1. Abre **BenitoTv** y escribe el título en el buscador.
2. Elige la película o el episodio.
3. Dale a Reproducir. Si tarda unos segundos en arrancar es normal:
   la app resuelve el servidor en ese momento.
4. Durante el video, pulsa cualquier flecha del control para ver los
   botones: −10 s, Pausa, +10 s, Subtítulos, Pantalla y Configuración.
5. En **Configuración** cambias de servidor, de escalado, de audio y
   de subtítulos. Atrás cierra el menú sin salir del video.

## Versiones

- **v1.5** — Navegación con el control arreglada, interfaz más densa
  (6 tarjetas por fila) y catálogo en la nube (se actualiza solo cada día).
- **v1.4.2** — Reproducción arreglada (películas y series en español, HD).
- **v1.4** — Motor directo YetiPelis (sin intermediarios), idioma preferido
  en vez de servidor.
- **v3.1** — Paneles de Configuración y Audio que caben en la pantalla
  (antes se cortaban), nombre e ícono de BenitoTv.
- **v3.0** — Menú de Configuración con chips de servidor, 5 modos de
  escalado, panel de audio con pistas reales, corrección del video
  estirado.
- **v2** — Botón de audio, botones del player seleccionables con el
  control, cambio de servidor 12 → 13 → 14.
- **v1** — MVP: buscar y reproducir.

## Aviso

BenitoTv es un proyecto casero, sin afiliación con los sitios de donde
obtiene el contenido. Úsala bajo tu responsabilidad y respeta la ley de
tu país. El código fuente no se publica en este repositorio: aquí solo
está este README y las APK en
[Releases](../../releases).
