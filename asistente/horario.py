"""Lee el horario semanal directamente de la app "Semana en Bloques"."""
import json
import re
from datetime import datetime
from pathlib import Path

ARCHIVO = Path.home() / "semana-app" / "index.html"
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_SIN_ACENTO = {"miercoles": "miércoles", "sabado": "sábado"}


def _bloques():
    html = ARCHIVO.read_text(encoding="utf-8")
    m = re.search(r"var B = \[(.*?)\n\];", html, re.S)
    if not m:
        raise ValueError(f"No encontré la lista de bloques en {ARCHIVO}")
    filas = re.findall(r"\[\s*\d+\s*,.*?\]", m.group(1))
    return [json.loads(f) for f in filas]


def _indice_dia(dia: str) -> int:
    dia = dia.strip().lower()
    hoy = datetime.now().weekday()
    if dia in ("", "hoy"):
        return hoy
    if dia == "mañana":
        return (hoy + 1) % 7
    dia = _SIN_ACENTO.get(dia, dia)
    if dia not in DIAS:
        raise ValueError(f"Día no reconocido: {dia}. Usa hoy, mañana o lunes…domingo.")
    return DIAS.index(dia)


def horario_del_dia(dia: str = "hoy") -> str:
    i = _indice_dia(dia)
    lineas = [f"{DIAS[i].capitalize()}:"]
    for d, ini, fin, titulo, detalle, cat in _bloques():
        if d == i:
            extra = f" ({detalle})" if detalle else ""
            lineas.append(f"  {ini}–{fin}  {titulo}{extra} [{cat}]")
    return "\n".join(lineas)


def que_toca_ahora() -> str:
    ahora = datetime.now()
    hoy, hm = ahora.weekday(), ahora.strftime("%H:%M")
    del_dia = [b for b in _bloques() if b[0] == hoy]
    actual = next((b for b in del_dia if b[1] <= hm < b[2]), None)
    siguiente = next((b for b in del_dia if b[1] > hm), None)
    partes = [f"Son las {hm} del {DIAS[hoy]}."]
    partes.append(f"Ahora: {actual[3]} ({actual[1]}–{actual[2]})." if actual else "Ahora no hay bloque asignado.")
    if siguiente:
        partes.append(f"Después: {siguiente[3]} a las {siguiente[1]}.")
    return " ".join(partes)
