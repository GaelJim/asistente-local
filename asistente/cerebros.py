"""Los dos "cerebros": el modelo local (Ollama) y Claude (API de Anthropic)."""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ollama

from . import herramientas

PERSONALIDAD = Path(__file__).resolve().parent.parent / "personalidad.md"

NOMBRE = os.getenv("NOMBRE_USUARIO", "Gael")

OPERACION = f"""
EL USUARIO
Se llama {NOMBRE}. Llámalo por su nombre de forma natural (al saludar, al dar una advertencia o al cerrar
una idea importante), no en cada frase.
La interfaz ya le confirma que recibiste cada mensaje ("Entendido, señor…"): no empieces tus respuestas
con "Entendido", "Claro" ni otra confirmación; ve directo a la respuesta.
""" + """
OPERACIÓN EN LA COMPUTADORA
Operas en la computadora Windows del usuario. Responde siempre en español; tus respuestas pueden leerse en voz alta.
Usa las herramientas para actuar en vez de explicar cómo hacerlo. Las rutas relativas parten de C:\\Users\\gaelj.
Las acciones que cambian algo piden confirmación al usuario: si te dice que no, no insistas.
Para preguntas sobre su día, clases, comida o gym, consulta su horario con las herramientas.
Sus notas personales están en Obsidian: usa buscar_en_notas, leer_nota y notas_recientes para consultarlas.
Nunca inventes el contenido de un archivo o el resultado de un comando: léelo o ejecútalo."""


def _sistema() -> str:
    """Personalidad (editable en personalidad.md) + reglas de operación."""
    try:
        return PERSONALIDAD.read_text(encoding="utf-8").strip() + "\n" + OPERACION
    except FileNotFoundError:
        return OPERACION.strip()


SISTEMA = _sistema()

# El modelo local (8B) se pierde con la personalidad completa: recibe una versión condensada.
SISTEMA_LOCAL = """Eres un asistente personal: profesional, calmado, preciso y discreto. Responde en español.
- Sé directo y conciso. Pregunta simple → respuesta simple, sin encabezados ni "Siguiente paso".
- No le des la razón al usuario para agradarle: si algo es incorrecto, dilo y explica por qué.
- Nunca inventes datos, archivos, resultados ni acciones. Si no sabes algo, dilo.
- Antes de responder sobre el horario, archivos o la computadora, CONSULTA con las herramientas; no supongas.
- Para la fecha, el día o la hora usa SIEMPRE fecha_hora: nunca los adivines. Esto aplica aunque te pidan ser breve.
- Si el usuario dice "mañana", "hoy" o un día, pásalo tal cual a ver_horario.
""" + OPERACION

MAX_PASOS = 15
# 8k de contexto: qwen3:8b cabe completo en los 8 GB de la RTX 5050 (con 16k, una parte se iba
# al CPU y era la mitad de rápido).
CONTEXTO = 8192
MAX_MENSAJES = 24
MANTENER = "30m"  # cuánto tiempo deja Ollama el modelo cargado sin uso (por defecto son 5 min)


def _boveda_o_nada() -> str:
    try:
        return str(herramientas._boveda())
    except Exception:
        return "(no encontrada)"


class CerebroLocal:
    def __init__(self, modelo: str, escalar=None):
        self.modelo = modelo
        self.escalar = escalar  # función que manda la tarea a Claude, o None
        sistema = SISTEMA_LOCAL
        self.tools = herramientas.para_ollama()
        if escalar:
            sistema += ("\n\nREGLA IMPORTANTE: si la petición pide analizar, planear, recomendar, comparar, resumir algo "
                        "largo, redactar un texto o programar, o si pide tu opinión, que valides una decisión o "
                        "pregunta si algo es buena idea, llama a consultar_claude DE INMEDIATO, sin usar otras "
                        "herramientas antes ni intentar responder tú. Tú resuelves solo lo rápido y concreto: "
                        "consultas puntuales, buscar o abrir archivos y ejecutar acciones.")
            self.tools.append({"type": "function", "function": {
                "name": "consultar_claude",
                "description": "Pasa la tarea a un modelo mucho más capaz en la nube. Úsalo para tareas difíciles: "
                               "razonamiento largo, programación, redactar textos largos, o si ya fallaste dos veces.",
                "parameters": {"type": "object", "required": ["tarea"], "properties": {
                    "tarea": {"type": "string", "description": "La petición completa del usuario, con el contexto necesario"}}},
            }})
        self.mensajes = [{"role": "system", "content": sistema}]

    def precargar(self):
        """Sube el modelo a la tarjeta de video para que la primera respuesta no espere la carga."""
        ollama.chat(model=self.modelo, messages=[], keep_alive=MANTENER, options={"num_ctx": CONTEXTO})

    def _recortar(self):
        # Con 8k de contexto, una conversación larga desbordaría y Ollama cortaría el inicio
        # (incluido el sistema). Se conservan el sistema y los últimos mensajes desde un turno del usuario.
        if len(self.mensajes) <= MAX_MENSAJES:
            return
        resto = self.mensajes[-MAX_MENSAJES:]
        while resto and not (isinstance(resto[0], dict) and resto[0].get("role") == "user"):
            resto.pop(0)
        self.mensajes = self.mensajes[:1] + resto

    def responder(self, texto: str) -> str:
        self.mensajes.append({"role": "user", "content": texto})
        self._recortar()
        for _ in range(MAX_PASOS):
            r = ollama.chat(model=self.modelo, messages=self.mensajes, tools=self.tools,
                            think=False, keep_alive=MANTENER, options={"num_ctx": CONTEXTO})
            self.mensajes.append(r.message)
            if not r.message.tool_calls:
                return r.message.content or ""
            for call in r.message.tool_calls:
                nombre, args = call.function.name, dict(call.function.arguments or {})
                herramientas.avisar(f"🔧 {nombre}({_resumen(args)})")
                if nombre == "consultar_claude" and self.escalar:
                    respuesta = self.escalar(args.get("tarea", texto))
                    self.mensajes.append({"role": "tool", "tool_name": nombre, "content": respuesta})
                    return respuesta
                resultado, _ = herramientas.ejecutar(nombre, args)
                self.mensajes.append({"role": "tool", "tool_name": nombre, "content": resultado})
        return "Me detuve: la tarea necesitó demasiados pasos."

    def reiniciar(self):
        self.mensajes = self.mensajes[:1]


class CerebroClaude:
    MODELO = "claude-opus-5-5"

    def __init__(self):
        import anthropic
        self.client = anthropic.Anthropic()
        self.mensajes = []
        self.tools = herramientas.para_claude()

    @staticmethod
    def disponible() -> bool:
        return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))

    def responder(self, texto: str) -> str:
        self.mensajes.append({"role": "user", "content": texto})
        for _ in range(MAX_PASOS):
            r = self.client.beta.messages.create(
                model=self.MODELO,
                max_tokens=16000,
                system=SISTEMA,
                tools=self.tools,
                messages=self.mensajes,
                output_config={"effort": "medium"},
                # Si los filtros de seguridad rechazan la petición, la API la reintenta en otro modelo.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            # Se agrega el contenido completo (incluidos los bloques de razonamiento) sin editar nada.
            self.mensajes.append({"role": "assistant", "content": r.content})
            if r.stop_reason == "refusal":
                motivo = r.stop_details.explanation if r.stop_details else ""
                return f"Claude no quiso hacer esto. {motivo}".strip()
            if r.stop_reason != "tool_use":
                return "".join(b.text for b in r.content if b.type == "text")
            resultados = []
            for b in r.content:
                if b.type == "tool_use":
                    herramientas.avisar(f"🔧 {b.name}({_resumen(b.input)})  [Claude]")
                    resultado, es_error = herramientas.ejecutar(b.name, b.input)
                    resultados.append({"type": "tool_result", "tool_use_id": b.id,
                                       "content": resultado, "is_error": es_error})
            self.mensajes.append({"role": "user", "content": resultados})
        return "Me detuve: la tarea necesitó demasiados pasos."

    def reiniciar(self):
        self.mensajes = []


class CerebroClaudeCode:
    """Claude a través de Claude Code (`claude -p`): usa tu suscripción, no la API.

    Leer y buscar no pide permiso. Todo lo demás (escribir, editar, ejecutar) pasa por
    permisos_mcp.py → servidor local de este proceso → confirmar() en la terminal.
    """
    LECTURA = "Read Glob Grep WebSearch WebFetch"
    EXTRA = ("\nPuedes leer, escribir y editar archivos y ejecutar comandos. Cada acción que cambie algo le "
             "pide permiso al usuario en su terminal: si la niega, no la intentes de otra forma; explica qué "
             "faltó o pregunta. Haz solo lo que se te pidió. El horario está en semana-app\\index.html "
             "(var B; día 0 = lunes). Sus notas de Obsidian están en la bóveda "
             f"{_boveda_o_nada()}: búscalas con Grep/Glob y léelas con Read.")

    def __init__(self):
        self.exe = self._ejecutable()
        self.sesion = None
        tmp = Path(tempfile.gettempdir())
        # La personalidad va en un archivo: como argumento, sus saltos de línea y "%" se romperían.
        self.archivo_sistema = tmp / "asistente_sistema.md"
        self.archivo_sistema.write_text(SISTEMA + self.EXTRA, encoding="utf-8")
        url, token = _servidor_permisos()
        self.archivo_mcp = tmp / "asistente_mcp.json"
        self.archivo_mcp.write_text(json.dumps({"mcpServers": {"asistente": {
            # python.exe y no pythonw.exe: el conector habla por stdin/stdout con Claude Code.
            "command": str(Path(sys.executable).with_name("python.exe")), "args": ["-m", "asistente.permisos_mcp"],
            "env": {"ASISTENTE_PERMISOS_URL": url, "ASISTENTE_PERMISOS_TOKEN": token,
                    "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
                    **({"ASISTENTE_PERMISOS_LOG": os.environ["ASISTENTE_PERMISOS_LOG"]}
                       if os.getenv("ASISTENTE_PERMISOS_LOG") else {})},
        }}}), encoding="utf-8")

    @staticmethod
    def _ejecutable():
        # claude.cmd solo envuelve a claude.exe; se llama al .exe para no pasar por cmd.exe.
        exe = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe"
        return str(exe) if exe.exists() else shutil.which("claude")

    @classmethod
    def disponible(cls) -> bool:
        return bool(cls._ejecutable())

    def responder(self, texto: str) -> str:
        cmd = [self.exe, "-p", "--output-format", "json", "--allowedTools", self.LECTURA,
               # Modo explícito: sin él, Claude Code puede arrancar en "auto" y aprobar acciones solo.
               "--permission-mode", "default",
               "--permission-prompt-tool", "mcp__asistente__aprobar",
               # Solo nuestro conector (no los del usuario, que agregan segundos de arranque) y sin skills.
               "--mcp-config", str(self.archivo_mcp), "--strict-mcp-config", "--disable-slash-commands",
               "--append-system-prompt-file", str(self.archivo_sistema)]
        if self.sesion:
            cmd += ["--resume", self.sesion]
        # Que Claude Code espere lo que tardes en contestar un permiso (por defecto corta antes).
        entorno = {**os.environ, "MCP_TOOL_TIMEOUT": str(3600 * 1000)}
        # El mensaje va por stdin, no como argumento.
        r = subprocess.run(cmd, input=texto, capture_output=True, text=True, encoding="utf-8",
                           cwd=Path.home(), timeout=3600, env=entorno,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            datos = json.loads(r.stdout)
        except json.JSONDecodeError:
            return f"Claude Code falló: {(r.stderr or r.stdout).strip()[:500]}"
        if "Not logged in" in datos.get("result", ""):
            return "Claude Code no tiene sesión iniciada. Abre una terminal, corre `claude` y escribe /login."
        self.sesion = datos.get("session_id", self.sesion)
        return datos.get("result", "")

    def reiniciar(self):
        self.sesion = None


_PERMISOS = None
_TURNO = threading.Lock()  # una pregunta a la vez aunque Claude pida varias en paralelo


def _describir(herramienta: str, datos: dict) -> str:
    """Texto legible de lo que Claude Code quiere hacer."""
    ruta = datos.get("file_path") or datos.get("notebook_path") or datos.get("path")
    if herramienta == "Write":
        lineas = str(datos.get("content", "")).splitlines()
        vista = "\n".join(f"        │ {l[:100]}" for l in lineas[:8]) + ("\n        │ …" if len(lineas) > 8 else "")
        return f"[Claude] crear/sobrescribir {ruta} ({len(lineas)} líneas):\n{vista}"
    if herramienta in ("Edit", "MultiEdit"):
        cambios = datos.get("edits") or [datos]
        partes = [f"[Claude] editar {ruta}:"]
        for c in cambios[:4]:
            partes.append(f"        − {str(c.get('old_string', ''))[:150]!r}\n        + {str(c.get('new_string', ''))[:150]!r}")
        return "\n".join(partes)
    if herramienta in ("Bash", "PowerShell"):
        motivo = f"  ({datos['description']})" if datos.get("description") else ""
        return f"[Claude] ejecutar en {herramienta}{motivo}:\n        {datos.get('command', '')}"
    return f"[Claude] usar {herramienta}: {json.dumps(datos, ensure_ascii=False)[:300]}"


def _servidor_permisos():
    """Servidor local (127.0.0.1, puerto libre) que recibe las solicitudes de permisos_mcp.py."""
    global _PERMISOS
    if _PERMISOS:
        return _PERMISOS
    token = secrets.token_urlsafe(24)

    class Manejador(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.headers.get("X-Token") != token:
                self.send_response(403)
                self.end_headers()
                return
            datos = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            with _TURNO:
                permitir = herramientas.confirmar(_describir(datos.get("herramienta", "?"), datos.get("datos", {})))
            cuerpo = json.dumps({"permitir": permitir}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(cuerpo)

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
    servidor.daemon_threads = True
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    _PERMISOS = (f"http://127.0.0.1:{servidor.server_port}/", token)
    return _PERMISOS


def _resumen(args: dict) -> str:
    return ", ".join(f"{k}={str(v)[:40]!r}" for k, v in args.items())
