# Asistente local

Asistente de IA que opera en tu computadora desde la terminal. Es **híbrido**:

- **Modelo local** (Ollama + `qwen3:8b` en tu RTX 5050): gratis, privado y funciona sin internet.
- **Claude** (opcional): el modelo local le pasa las tareas difíciles. Por defecto usa **Claude Code con tu
  suscripción** (sin costo extra, pero comparte tus límites de uso). Si pones una API key, usa la API en su lugar.
  Por Claude Code, Claude lee y busca libremente, y también puede escribir, editar y ejecutar comandos, pero
  **cada una de esas acciones te pide permiso en la terminal** (`[Claude] …  ¿Lo permites? [s/N]`).
  Cómo funciona: Claude Code arranca el conector `asistente/permisos_mcp.py` (`--permission-prompt-tool`), que
  le pasa cada solicitud al asistente por un servidor local con clave aleatoria; el asistente te pregunta y
  devuelve tu respuesta. Si algo falla en el camino, la acción se niega. El modo de permisos se fija en
  `default` para que Claude Code nunca apruebe nada por su cuenta.

## Qué puede hacer

| Herramienta | ¿Pide permiso? |
|---|---|
| Listar carpetas, buscar y leer archivos, crear carpetas | No |
| Escribir o sobrescribir archivos, mover o renombrar | **Sí** |
| Mandar a la Papelera (nunca borra para siempre) | **Sí** |
| Abrir apps, archivos o URLs | **Sí** |
| Ejecutar comandos de PowerShell | **Sí** |
| Ver tu horario y decirte qué toca ahora (lee `semana-app\index.html`) | No |

Con `/voz` le hablas (Whisper corre local en el CPU) y te responde con **Kokoro** (`kokoro-onnx`), también
local y en el CPU. El modelo está en `kokoro\` (~340 MB). En `.env`:
`VOZ_KOKORO` = `ef_dora` (mujer), `em_alex` o `em_santa` (hombres), y `VELOCIDAD_VOZ` (1.0 = normal).
Si no encuentra el modelo, usa la voz de Windows ("Sabina").

**Micrófono:** se elige con `MICROFONO` en `.env` (parte del nombre). El predeterminado de Windows en esta
laptop ("USB Audio Device") graba solo silencio, por eso está fijado el integrado ("Microphone Array").
`/microfono` los prueba mientras hablas y guarda el que mejor te escucha. Si no te escucha, el asistente
te avisa en vez de quedarse "pensando".
Los permisos siempre se dan desde el teclado, también en modo voz.

## App de ventana (la forma normal de usarlo)

El acceso directo **Asistente IA** del escritorio abre una sola ventana con el orbe y el chat
(`pythonw -m asistente --app`, sin consola). Ahí:

- Escribes (Enter envía, Shift+Enter hace salto de línea) o tocas 🎙️ para hablar (clic para empezar y otro para terminar).
- Eliges quién responde: **Auto / Local / Claude**.
- **Responde siempre con voz.** El botón **🔊 Voz / 🔇 Silencio** la silencia (si está hablando, se calla
  al instante) y la vuelve a activar. Al abrir la app empieza con voz; `HABLAR_RESPUESTAS=0` en `.env` la
  hace empezar silenciada. La voz se carga sola al arrancar (~15 s).
- **Se puede interrumpir:** mientras habla, mandar otro mensaje o tocar 🎙️ lo calla al instante (~0.2 s)
  y atiende lo nuevo. Mientras *piensa* la respuesta sí hay que esperar.
- Te llama por tu nombre: `NOMBRE_USUARIO` en `.env` (Gael).
- **Confirma cada mensaje al instante** ("Entendido, señor. Enseguida lo hago.", "Un momento, señor.",
  "A la orden, Gael."…) en voz y en el chat, mientras el modelo piensa. La frase depende de si es una
  acción, una pregunta o algo que va a Claude, y no se repite seguida. Las frases están en `ACUSES`
  (`asistente/nucleo.py`) y su audio se genera al arrancar para que suenen en ~0.2 s.
- Los permisos aparecen como tarjetas con **Permitir / Negar**, tanto los del modelo local como los de Claude.
- ⋯ → Nueva conversación, o elegir el micrófono.
- Al cerrar la ventana, el asistente se apaga solo (~20 s). La conversación vive solo en memoria.
- Si abres el acceso directo otra vez, trae la ventana que ya está abierta en lugar de arrancar otra.
- Lo que pasa por dentro va a `asistente.log`.

Seguridad: el servidor (`asistente/app.py`) solo escucha en 127.0.0.1:47321 y exige una clave aleatoria
por sesión (va en el `#t=…` de la URL); sin ella responde 403, igual que a peticiones con otro `Host`.
Así ninguna página web puede mandarle mensajes al asistente ni aprobar permisos.

La versión de consola sigue disponible con `Asistente.bat`.

## Obsidian

Herramientas `buscar_en_notas`, `leer_nota`, `notas_recientes` y `escribir_en_nota` (esta última pide
permiso). Usan la bóveda que Obsidian tenga abierta (o `OBSIDIAN_VAULT` en `.env`). Claude también puede
leer las notas: lo que lea pasa por Anthropic.

## Orbe 3D

`/orbe` (o `/voz`, que lo abre solo) muestra una ventana con un "cerebro" 3D hecho con three.js que
cambia de color según lo que hace el asistente y se mueve con la voz:

| Color | Estado |
|---|---|
| Azul | En espera |
| Verde agua | Escuchando (reacciona a tu micrófono) |
| Violeta | Pensando (modelo local) |
| Naranja | Consultando a Claude |
| Cian | Hablando (reacciona a la voz de Kokoro, con subtítulos) |

Funciona sin internet: three.js está en `orbe\vendor\`. Python sirve la página solo en `127.0.0.1`
(`asistente/orbe.py`) y le manda estado y volumen por Server-Sent Events. Si cierras la ventana,
`/orbe` la vuelve a abrir. El punto de la esquina se pone verde cuando está conectada.

## Instalación (en una computadora nueva)

Requisitos: Windows, Python 3.12, [Ollama](https://ollama.com) y, para usar Claude, Claude Code con sesión iniciada
(`npm install -g @anthropic-ai/claude-code` y luego `claude` → `/login`).

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
ollama pull qwen3:8b
copy .env.example .env
```

El modelo de voz (Kokoro) no está en el repositorio porque pesa 337 MB. Descarga estos dos archivos en `kokoro\`:

- https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
- https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin

Whisper (reconocimiento de voz) se descarga solo la primera vez que usas el micrófono.

## Uso

Doble clic en **Asistente.bat**, o:

```
.venv\Scripts\python.exe -m asistente
```

Comandos: `/modo auto|local|claude`, `/voz`, `/nuevo`, `/salir`.

## Agregar Claude

**Con tu suscripción (recomendado):** en una terminal corre `claude`, escribe `/login` e inicia sesión. Listo.

**Con la API (pagas por uso, aparte):**

1. Crea una clave en https://console.anthropic.com (se cobra por uso, aparte de la suscripción de Claude).
2. Copia `.env.example` como `.env` y pega la clave en `ANTHROPIC_API_KEY=`.
3. Reinicia el asistente: arranca en modo `auto`.

## Personalidad

Está en **`personalidad.md`**: edítalo y reinicia el asistente. Claude la recibe completa; el modelo local
recibe una versión condensada (`SISTEMA_LOCAL` en `asistente/cerebros.py`), porque con la completa se pierde.

En modo `auto`, los mensajes que piden criterio ("¿es buena idea?", "debería", "analiza", "recomiéndame"…)
y los modos `/ANALYZE /DETAILED /RESEARCH /PLAN /DEBUG /COMPARE` van directo a Claude.
`/BRIEF /TECH /ALERT /FOCUS` los resuelve el modelo local.

## Agregar una herramienta

En `asistente/herramientas.py`, escribe la función y agrégala a `HERRAMIENTAS`. Los dos modelos la ven
automáticamente. Si cambia algo en tu computadora, llama a `confirmar(...)` antes de actuar.
