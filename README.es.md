[Українська](README.md) · [English](README.en.md) · **Español** · [Português](README.pt.md) · [Deutsch](README.de.md) · [Français](README.fr.md) · [Polski](README.pl.md) · [Türkçe](README.tr.md) · [简体中文](README.zh.md)

# TwitchDropFarm

![Arquitectura](docs/architecture.en.png)

Diagrama interactivo: [abrir en el navegador](https://riasj1dar.github.io/TwitchDropFarm/architecture.en.html) (en GitHub se ve el código, no la página).


Consigue **timed drops** en Twitch sin un navegador abierto ni un directo en
pantalla. El programa lee tu inventario, decide qué merece la pena farmear,
encuentra un canal adecuado y entrega tiempo de visionado a Twitch — y muestra
las recompensas obtenidas en su ventana, en la bandeja del sistema y en Telegram.

Un binario por plataforma (Windows `.exe`, Linux, macOS), sin runtimes al lado:
ni Node.js, ni Playwright, ni navegador incluido. El inicio de sesión usa Edge,
Chrome o Chromium. La actualización automática es solo para el `.exe` de Windows.

![Ventana del programa](docs/window.en.png)

*La ventana de la versión 1.4. Datos de ejemplo.*

## Qué hace

- **Avisa cuando no llega a tiempo**: si queda menos tiempo que los minutos de
  visionado que aún faltan, lo dice con antelación.
- **Elige por sí mismo.** Cuatro modos: por lista de prioridad, por fecha límite
  más cercana, por mejor encaje (para completar tantas campañas como sea
  posible) o solo aquello a lo que tu cuenta está vinculada y donde se entrega un
  objeto real.
- **Vigila hasta 394 canales** mediante PubSub y cambia cuando un directo se
  apaga.
- **Reclama los drops automáticamente** y pasa de inmediato al siguiente.
- **Una ventana** con cuatro pestañas: Minería, Canales, Inventario, Ajustes.
  Nueva desde 1.4: de un vistazo se ve qué se está farmeando, cuánto falta y a qué hora
  estará listo. Hay búsqueda de canales, filtro del inventario y doce conjuntos de
  colores, cada uno oscuro y claro.
- **Bandeja del sistema**: minimizar, notificaciones, arranque en segundo plano.
- **Bot de Telegram**: estado, inventario, campañas, pausar/reanudar, cambio de
  canal, gestión de prioridades, reinicio completo — con botones o comandos.
- **Aplicación para Android** (desde 1.4): estado, pausa, canales y horario desde el
  móvil, sin configurar el router. [Instalar y vincular (en inglés)](docs/phone.en.md).
- **Dos ordenadores con una cuenta** (desde 1.4): las copias se coordinan mediante el
  mismo bot de Telegram y solo farmea una. Puede marcar el ordenador principal en
  Ajustes: el otro trabaja solo cuando el principal no está en línea.
- **Horario y modo de reposo** (desde 1.4): las horas para farmear y los canales que ver
  cuando no hay drops.
- **Sobrevive a los fallos**: caída de red, DNS que desaparece, suspensión del
  equipo, errores transitorios de Twitch. En el peor caso se reinicia solo.
- **Detecta el estancamiento**: si los minutos dejan de acumularse (por ejemplo,
  porque esa misma cuenta está viendo Twitch manualmente en otro sitio), lo avisa
  en lugar de callar.
- **Idiomas de la interfaz** (Ajustes): ucraniano por defecto, también English,
  Español, Português, Deutsch, Français, Polski, Türkçe, 简体中文. No hay ruso.
  El registro se queda en ucraniano. El bot de Telegram usa el mismo idioma que
  la ventana.

## Requisitos

- Windows 10/11 — soporte completo (ventana, bandeja, `.exe`, inicio automático, actualización automática)
- Linux / macOS — GUI+bandeja desde el binario o el código; inicio automático manual ([docs/autostart-linux-macos.md](docs/autostart-linux-macos.md)); sin actualización automática
- Python 3.10+ — código fuente o construir el binario
- Edge, Chrome o Chromium — solo para el primer inicio de sesión

## Descarga (v1.5.1)

Release: [v1.5.1](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/tag/v1.5.1).

| Plataforma | Archivo |
|---|---|
| Windows — instalador | [TwitchDropFarm-Setup-1.5.1.exe](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.1/TwitchDropFarm-Setup-1.5.1.exe) |
| Windows | [TwitchDropFarm.exe](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.1/TwitchDropFarm.exe) (actualización automática) |
| Linux x86_64 | [TwitchDropFarm-linux-x86_64](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.1/TwitchDropFarm-linux-x86_64) |
| macOS | [TwitchDropFarm-macos](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.1/TwitchDropFarm-macos) |
| Android | [TwitchDropFarm-Remote-1.5.1.apk](https://github.com/RiasJ1Dar/TwitchDropFarm/releases/download/v1.5.1/TwitchDropFarm-Remote-1.5.1.apk) |

`manifest.json` solo para autoactualización en Windows. Linux/macOS sin autoactualización. Arranque automático manual: [docs/autostart-linux-macos.md](docs/autostart-linux-macos.md).

## Ejecución

Desde el código fuente:

```bash
python -m venv env
env\Scripts\pip install -r requirements.txt
env\Scripts\python main.py
```

El `.exe` compilado:

```bash
dist\TwitchDropFarm.exe
```

En el primer arranque el programa abre una ventana del navegador con la página de
inicio de sesión de Twitch. Entra como siempre y la ventana se cerrará sola. Tras iniciar sesión, el token se guarda y no vuelve a pedirse.

### Argumentos

| Argumento | Qué hace |
|---|---|
| `--console` | sin ventana, solo consola — para un servidor o el arranque automático |
| `--tray` | arrancar minimizado en la bandeja |
| `--log` | llevar el registro aunque esté desactivado en Ajustes |
| `-v`, `-vv`, `-vvv` | más detalle en los registros (repetible) |
| `--auth-only` | autenticarse y salir |
| `--dump-inventory` | mostrar todas las campañas y drops, y salir |
| `--test-telegram` | enviar un mensaje de prueba y salir |
| `--export` | guardar el historial y el inventario en CSV y HTML en la carpeta de estado, y salir |
| `--probe-protocol` | comprobar que Twitch sigue aceptando las consultas del programa, y salir |
| `--version` | versión |

## Configuración

`settings.json` vive en el directorio de estado (más abajo) y se crea solo en el
primer arranque. Ejemplo:
[`settings.example.json`](settings.example.json).

| Clave | Significado |
|---|---|
| `farm_mode` | `0` — lista de prioridad, `1` — fecha límite más cercana, `2` — mejor encaje, `3` — solo campañas vinculadas |
| `language` | `uk` por defecto; también `en`, `es`, `pt`, `de`, `fr`, `pl`, `tr`, `zh`; `auto` — idioma de Windows. El bot sigue a la ventana |
| `priority` | juegos por orden de preferencia |
| `exclude` | juegos que no tocar |
| `farm_cosmetics` | aceptar campañas que solo dan insignias y emotes |
| `items_first` | primero los objetos del juego; las insignias, cuando no haya objetos (desde 1.4, activado por defecto) |
| `verify_channel_drops` | preguntar además a Twitch por los drops de cada canal. Desactivado por defecto: la comprobación a veces falla y descarta canales válidos |
| `primary_pc` | este es el ordenador principal: mientras está en línea, la copia del otro espera (desde 1.4, requiere el mismo bot de Telegram) |
| `start_in_tray` | arrancar minimizado |
| `tray_notifications` | notificaciones emergentes |
| `dark_theme` | tema oscuro de la ventana |
| `theme_preset` | conjunto de colores: vacío es «Twitch», o `ocean`, `arctic`, `teal`, `forest`, `gold`, `ember`, `cherry`, `rose`, `grape`, `mono`, `midnight` (doce conjuntos desde 1.4) |
| `progress_style` | `rainbow` — barra de progreso arcoíris, `state` — el color muestra el estado del farmeo |
| `festive` | decoración navideña: luces y nieve del 20 de diciembre al 10 de enero (desde 1.5, activado por defecto) |
| `drop_images` | descargar las imágenes de las recompensas y mostrarlas en la lista (caché ~6 MB) |
| `image_size` | tamaño de la imagen en la lista, 16–96 |
| `inventory_view` | `list` — lista densa, `tiles` — una tarjeta por campaña con sus recompensas |
| `watch_games` | juegos vigilados: aviso cuando aparece una campaña nueva |
| `autostart` | arrancar con Windows (la entrada se restaura si desaparece del registro) |
| `check_updates` | preguntar a GitHub si hay una versión nueva: al arrancar y luego dos veces al día |
| `skip_hopeless` | saltar las campañas en las que ya no da tiempo a ningún drop |
| `keep_log` | llevar registro (activado por defecto) |
| `log_dir` | carpeta del registro; vacío — `Documentos\TwitchDropFarm` |
| `hint_links` | avisar de campañas que requieren vincular la cuenta (para juegos de `priority` y `watch_games`) |
| `discord_webhook` | URL del webhook de Discord para eventos importantes (recompensas, atascos, vínculo perdido, errores); vacío — desactivado |
| `browser_path` | ruta al navegador si la detección automática falla |
| `proxy` | proxy para las peticiones |

Casi todo se cambia en la ventana, en la pestaña «Ajustes». Solo en el archivo:
`proxy`, `browser_path`, `verify_channel_drops`, `tray_notifications`
y los detalles de Telegram. Los cambios en el archivo se aplican tras reiniciar.

### Telegram

1. Crea un bot con [@BotFather](https://t.me/BotFather) y copia el token.
2. Escribe cualquier cosa a tu bot para que vea tu `chat_id`.
3. En `settings.json`:

```json
"telegram": {
    "enabled": true,
    "bot_token": "TU_TOKEN_AQUI",
    "chat_ids": [TU_CHAT_ID],
    "allow_control": true,
    "notify_critical": true,
    "notify_rewards": true,
    "notify_routine": false,
    "report_every_hours": 6
}
```

4. Comprueba: `main.py --test-telegram`

`chat_ids` es una lista blanca. Todo lo que llegue de otro sitio se ignora, así
que un desconocido que encuentre el bot no podrá controlar el miner.

Comandos: `/status`, `/inventory`, `/campaigns`, `/pause`, `/resume`,
`/switch <canal>`, `/priority add|remove <juego>`, `/reload`, `/hide`, `/show`, `/reboot`,
`/watch add|remove <juego>`, `/report [días]`, `/export`, `/update`, `/menu`, `/help`.
`/report` resume los últimos 90 días (de 1 a 365), `/update` instala una actualización encontrada.
La mayoría de los comandos también están como botones en `/menu`.

## Dónde vive el estado

`%LOCALAPPDATA%\TwitchDropFarm\`

```
auth.json        token de Twitch
cookies.jar      cookies
settings.json    configuración
log.txt          registro: en Documentos/TwitchDropFarm, no aquí
history.jsonl    historial de drops (para /report y la exportación)
seen-campaigns.json  campañas ya vistas (para watch_games)
theme.json       tema guardado desde la ventana
images           caché de imágenes de recompensas
lock.file        protección contra dos copias en un mismo ordenador
browser_profile  perfil del navegador para el inicio de sesión
```

El registro va a `Documentos\TwitchDropFarm\log.txt` (o a `log_dir`); si no hay carpeta de
Documentos, a la carpeta de estado. La exportación (`--export`, `/export`) escribe `history.csv`,
`history.html`, `inventory.csv` e `inventory.html` en la carpeta de estado.

El directorio de estado es uno por usuario y no está junto al programa; de lo
contrario, cada copia nueva pediría iniciar sesión otra vez. Para lo contrario
(un pendrive, un ordenador ajeno), coloca un archivo vacío `portable.txt` junto
al `.exe`: el estado vivirá allí.

## Compilación

```bash
env\Scripts\python.exe -m PyInstaller build.spec --noconfirm
```

Tres formas fáciles de tropezar:

- **Detén el `.exe` en ejecución** antes de compilar, o saldrá `PermissionError`.
- **No interrumpas la compilación.** Un PyInstaller abortado deja un `.exe`
  truncado que muere con `DLL load failed while importing _tkinter`. Parece un
  defecto del código, pero no lo es.
- **No añadas `--clean`** sin motivo: más lento y sin beneficio.

## Comprobaciones

```bash
main.py --dump-inventory     todas las campañas del Twitch real
main.py --test-telegram      el bot
tests\core_check.py          lógica del núcleo (sin red)
tests\bot_check.py           pruebas del bot (sin red)
tests\live_check.py          el núcleo contra el Twitch real
```

## Cómo está montado

```
core/protocol   hechos sobre la API privada de Twitch — no decisiones nuestras
core/config     rutas, intervalos, límites
core/toolbox    utilidades independientes
core/api        red, reintentos, resistencia
core/identity   token y cabeceras
core/model      campañas y drops
core/channels   canales y entrega del visionado
core/pubsub     suscripciones
core/miner      solo lógica de decisión
auth/           inicio de sesión en Twitch en una ventana del navegador
gui/            ventana y bandeja
notify/         Telegram
```

La separación es deliberada: `protocol` describe lo que dicta Twitch (hashes de
persisted queries de GraphQL, la forma del visionado HLS, nombres de
los topics), mientras que `config` guarda lo que decidimos nosotros. Mezclarlos
significa no saber cuál de los dos se puede cambiar.

El control del navegador es un cliente propio del Chrome DevTools Protocol sobre
`aiohttp`. Playwright y Selenium no se usan a propósito: ambos arrastran sus
propios runtimes, y el requisito del proyecto es un único `.exe` autosuficiente.

## Limitaciones

- Solo Windows. Nada en la arquitectura impide portarlo, pero las rutas del
  navegador, la bandeja y el arranque automático están escritos para Windows.
- Twitch no promete que su API privada se mantenga igual. Si cambian los hashes
  de las persisted queries, lo que hay que arreglar es `core/protocol.py`.
- Una cuenta por proceso.

## Advertencia

El programa hace lo mismo que haría un directo abierto en el navegador, solo que
sin una persona delante de la pantalla. Automatizar el visionado puede entrar en
conflicto con las Condiciones de Servicio de Twitch. El riesgo es del usuario; el
autor no asume responsabilidad por las consecuencias para tu cuenta.

## Licencia

MIT — véase [LICENSE](LICENSE).
