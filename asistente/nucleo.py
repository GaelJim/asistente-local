"""El asistente en sí: decide quién responde cada mensaje. Lo usan la consola y la app de ventana."""
import os
import random
import re
import threading

from . import herramientas
from .cerebros import CerebroClaude, CerebroClaudeCode, CerebroLocal
from .orbe import OrbeNulo

MODELO_LOCAL = os.getenv("MODELO_LOCAL", "qwen3:8b")

# Modos de personalidad.md: se le pasan al modelo tal cual.
MODOS_PESADOS = {"/ANALYZE", "/DETAILED", "/RESEARCH", "/PLAN", "/DEBUG", "/COMPARE"}
MODOS_LIGEROS = {"/BRIEF", "/TECH", "/ALERT", "/FOCUS"}
# Frases que piden criterio: en modo auto van directo a Claude, sin depender del modelo local.
PIDE_CRITERIO = re.compile(
    r"buena idea|mala idea|qu[eé] opinas|deber[ií]a|me conviene|conviene|recomi[eé]nd|recomendaci|"
    r"analiza|planea|planifica|compara|ventajas|desventajas|qu[eé] har[ií]as|tengo raz[oó]n|"
    r"verdad que|cu[aá]l es mejor|ay[uú]dame a decidir|redacta|escr[ií]beme un|programa", re.I)

# El modelo local sigue mejor una instrucción concreta que el nombre del modo.
INSTRUCCION_LOCAL = {
    "/BRIEF": "Responde en máximo 2 frases. Sin listas, sin encabezados, sin 'Siguiente paso'. "
              "Si necesitas un dato (hora, horario, archivos, notas), consúltalo con las herramientas primero.",
    "/TECH": "Responde desde una perspectiva técnica: objetivo, luego solución, y menciona riesgos de seguridad si los hay.",
    "/ALERT": "Prioriza los riesgos y consecuencias de lo que se plantea; sé directo.",
    "/FOCUS": "Responde solo lo esencial para el objetivo principal; ignora lo secundario.",
}


NOMBRE = os.getenv("NOMBRE_USUARIO", "Gael")
# Confirmación inmediata al recibir cada mensaje, mientras el modelo piensa la respuesta.
ACUSES = {
    "accion": ["Entendido, señor. Enseguida lo hago.", "Enseguida, señor.", "Lo ejecuto, señor.",
               f"A la orden, {NOMBRE}.", "Entendido. Me pongo en ello.", "Copiado, señor. Lo hago ahora."],
    "pregunta": ["Entendido, señor. Déjame revisar.", f"Enseguida lo reviso, {NOMBRE}.", "Un momento, señor.",
                 "Entendido. Lo consulto."],
    "claude": ["Entendido, señor. Esto lo analizo a fondo.", f"Enseguida, {NOMBRE}. Lo pienso con calma.",
               "Copiado, señor. Dame un momento para analizarlo."],
}
PREGUNTA = re.compile(r"\?\s*$|^\s*¿|^\s*(qu[eé]|cu[aá]l|cu[aá]nd|c[oó]mo|d[oó]nde|qui[eé]n|por ?qu[eé])\b", re.I)


def es_modo_personalidad(texto: str) -> bool:
    return texto.startswith("/") and texto.split()[0].upper() in MODOS_PESADOS | MODOS_LIGEROS


class Asistente:
    def __init__(self):
        # Con API key se usa la API; si no, Claude Code con tu suscripción.
        if CerebroClaude.disponible():
            self.claude, self.via = CerebroClaude(), "API"
        elif CerebroClaudeCode.disponible():
            self.claude, self.via = CerebroClaudeCode(), "Claude Code (tu suscripción)"
        else:
            self.claude, self.via = None, ""
        self.local = CerebroLocal(MODELO_LOCAL, escalar=self._escalar if self.claude else None)
        self.local_solo = CerebroLocal(MODELO_LOCAL)
        self.modo = "auto" if self.claude else "local"
        self.orbe = OrbeNulo()
        self._uso_claude = False
        self._ultimo_acuse = ""
        # Carga el modelo en segundo plano mientras escribes tu primera pregunta.
        threading.Thread(target=self._precargar, daemon=True).start()

    def _precargar(self):
        try:
            self.local.precargar()
        except Exception:
            pass  # si Ollama no está listo, la primera pregunta lo cargará

    def _escalar(self, tarea: str) -> str:
        herramientas.avisar(f"☁️ Pasando la tarea a Claude vía {self.via}…")
        self.orbe.estado("nube")
        self._uso_claude = True
        return self.claude.responder(tarea)

    def poner_modo(self, modo: str) -> str:
        if modo not in ("auto", "local", "claude"):
            return "Modos: auto, local, claude."
        if modo != "local" and not self.claude:
            return "Claude no está disponible: instala Claude Code o pon ANTHROPIC_API_KEY en .env."
        self.modo = modo
        return f"Modo: {modo}"

    def nuevo(self):
        for c in (self.local, self.local_solo, self.claude):
            if c:
                c.reiniciar()

    def va_a_claude(self, texto: str) -> bool:
        if not self.claude:
            return False
        modo_personalidad = texto.split()[0].upper() if texto.startswith("/") else ""
        return (self.modo == "claude" or texto.startswith("!")
                or (self.modo == "auto" and (modo_personalidad in MODOS_PESADOS
                                             or (not texto.startswith("/") and bool(PIDE_CRITERIO.search(texto))))))

    def acuse(self, texto: str) -> str:
        """Frase corta de "recibido" según el tipo de mensaje, sin repetir la anterior."""
        sin_modo = texto.split(maxsplit=1)[1] if es_modo_personalidad(texto) and " " in texto else texto
        tipo = "claude" if self.va_a_claude(texto) else "pregunta" if PREGUNTA.search(sin_modo.lstrip("!")) else "accion"
        opciones = [f for f in ACUSES[tipo] if f != self._ultimo_acuse]
        self._ultimo_acuse = random.choice(opciones)
        return self._ultimo_acuse

    def responder(self, texto: str) -> tuple[str, str]:
        """Devuelve (respuesta, origen), con origen "local" o "claude"."""
        modo_personalidad = texto.split()[0].upper() if texto.startswith("/") else ""
        if self.modo == "auto" and self.claude and (
                modo_personalidad in MODOS_PESADOS
                or (not texto.startswith(("/", "!")) and PIDE_CRITERIO.search(texto))):
            texto = "!" + texto  # el modelo local no da el ancho para esto
        elif modo_personalidad in INSTRUCCION_LOCAL and self.modo != "claude":
            resto = texto.split(maxsplit=1)[1] if " " in texto else ""
            texto = f"[{INSTRUCCION_LOCAL[modo_personalidad]}]\n{resto}"

        cerebro = {"auto": self.local, "local": self.local_solo, "claude": self.claude}[self.modo]
        if texto.startswith("!"):
            if not self.claude:
                return "Claude no está disponible.", "local"
            texto, cerebro = texto[1:].strip(), None

        self._uso_claude = self.modo == "claude"
        self.orbe.estado("nube" if self._uso_claude or cerebro is None else "pensando")
        try:
            if cerebro is None:
                respuesta = self._escalar(texto)
                # Para que el modelo local pueda ejecutar lo que Claude proponga si le dices "hazlo".
                self.local.mensajes += [{"role": "user", "content": texto},
                                        {"role": "assistant", "content": respuesta}]
            else:
                respuesta = cerebro.responder(texto)
        except Exception as e:
            respuesta = f"Algo falló: {type(e).__name__}: {e}"
        return respuesta, "claude" if self._uso_claude else "local"
