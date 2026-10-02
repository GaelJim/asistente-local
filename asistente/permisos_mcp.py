"""Conector MCP que Claude Code usa para pedir permiso (--permission-prompt-tool).

Claude Code lo arranca como subproceso. Cada solicitud se reenvía al asistente, que es quien
le pregunta al usuario en la terminal, por un servidor local protegido con una clave aleatoria.
"""
import json
import os
import urllib.request

from mcp.server.mcpserver import MCPServer

URL = os.environ["ASISTENTE_PERMISOS_URL"]
TOKEN = os.environ["ASISTENTE_PERMISOS_TOKEN"]
REGISTRO = os.environ.get("ASISTENTE_PERMISOS_LOG")  # solo para depurar

servidor = MCPServer("asistente")


# structured_output=False: Claude Code lee la respuesta como texto JSON. Con la salida estructurada
# que mcp 2.x activa por defecto, la envuelve en {"result": ...} y Claude Code la toma como inválida.
@servidor.tool(description="Pide permiso al usuario antes de que Claude Code use una herramienta.",
               structured_output=False)
def aprobar(tool_name: str, input: dict, tool_use_id: str = "") -> str:
    if REGISTRO:
        with open(REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tool_name": tool_name, "input": input, "tool_use_id": tool_use_id},
                               ensure_ascii=False) + "\n")
    try:
        peticion = urllib.request.Request(
            URL, data=json.dumps({"herramienta": tool_name, "datos": input}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Token": TOKEN})
        with urllib.request.urlopen(peticion, timeout=3600) as r:
            respuesta = json.loads(r.read())
    except Exception as e:
        respuesta = {"permitir": False, "motivo": f"No pude preguntarle al usuario: {e}"}
    if respuesta.get("permitir"):
        return json.dumps({"behavior": "allow", "updatedInput": input})
    return json.dumps({"behavior": "deny",
                       "message": respuesta.get("motivo") or "El usuario no lo permitió. No lo intentes de otra forma."})


if __name__ == "__main__":
    servidor.run()
