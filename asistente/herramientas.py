"""Herramientas que el asistente puede usar en la computadora.

Cada herramienta se define una sola vez y se exporta en el formato de Ollama
y en el de Claude. Las que cambian algo (escribir, mover, borrar, ejecutar)
siempre piden confirmación en el teclado antes de correr.
"""
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from send2trash import send2trash

from . import horario

HOME = Path.home()
MAX_LECTURA = 20_000  # caracteres


def _carpetas_reales() -> dict:
    """Ubicación real de Escritorio, Documentos, etc. (pueden estar en OneDrive)."""
    claves = {"Desktop": ("escritorio", "desktop"), "Personal": ("documentos", "mis documentos", "documents"),
              "{374DE290-123F-4565-9164-39C4925E467B}": ("descargas", "downloads"),
              "My Pictures": ("imágenes", "imagenes", "pictures"), "My Music": ("música", "musica", "music"),
              "My Video": ("videos", "vídeos", "videos")}
    alias = {}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            for clave, nombres in claves.items():
                try:
                    real = Path(os.path.expandvars(winreg.QueryValueEx(k, clave)[0]))
                except OSError:
                    continue
                for n in nombres:
                    alias[n] = real
    except OSError:
        pass
    return alias


CARPETAS = _carpetas_reales()


def _ruta(p: str) -> Path:
    ruta = (HOME / Path(os.path.expandvars(os.path.expanduser(p)))).resolve()
    # "Descargas\x.pdf" o "C:\Users\gaelj\Desktop\x" → la carpeta real de Windows.
    try:
        partes = ruta.relative_to(HOME).parts
    except ValueError:
        return ruta
    if partes and partes[0].lower() in CARPETAS:
        return CARPETAS[partes[0].lower()].joinpath(*partes[1:])
    return ruta


def _preguntar_en_consola(accion: str) -> bool:
    print(f"\n⚠️  El asistente quiere: {accion}")
    return input("   ¿Lo permites? [s/N] ").strip().lower() in ("s", "si", "sí", "y")


# La app de ventana reemplaza estas dos para mostrar permisos como botones y la actividad en el chat.
PREGUNTAR = _preguntar_en_consola
AVISAR = print


def confirmar(accion: str) -> bool:
    return PREGUNTAR(accion)


def avisar(texto: str):
    AVISAR(texto)


# ── Implementaciones ────────────────────────────────────────────────────────

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre"]


def fecha_hora() -> str:
    # En español explícito: con %A sale "Wednesday" y el modelo lo traducía mal.
    a = datetime.now()
    return f"{DIAS[a.weekday()]} {a.day} de {MESES[a.month - 1]} de {a.year}, {a:%H:%M}"


def listar_carpeta(ruta: str = ".") -> str:
    p = _ruta(ruta)
    items = sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
    lineas = [f"{p}:"]
    for x in items[:200]:
        lineas.append(f"  📁 {x.name}/" if x.is_dir() else f"  📄 {x.name}  ({x.stat().st_size:,} B)")
    if len(items) > 200:
        lineas.append(f"  … y {len(items) - 200} más")
    return "\n".join(lineas)


def buscar_archivos(patron: str, carpeta: str = ".") -> str:
    base = _ruta(carpeta)
    res = []
    for x in base.rglob(patron):
        if any(parte.startswith(".") or parte in ("node_modules", "AppData") for parte in x.relative_to(base).parts):
            continue
        res.append(str(x))
        if len(res) >= 50:
            break
    return "\n".join(res) or "No encontré nada."


def leer_archivo(ruta: str) -> str:
    texto = _ruta(ruta).read_text(encoding="utf-8", errors="replace")
    if len(texto) > MAX_LECTURA:
        return texto[:MAX_LECTURA] + f"\n[… recortado, el archivo tiene {len(texto):,} caracteres]"
    return texto


def escribir_archivo(ruta: str, contenido: str) -> str:
    p = _ruta(ruta)
    verbo = "SOBRESCRIBIR" if p.exists() else "crear"
    if not confirmar(f"{verbo} {p} ({len(contenido):,} caracteres)"):
        return "El usuario no lo permitió."
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(contenido, encoding="utf-8")
    return f"Guardado en {p}"


def crear_carpeta(ruta: str) -> str:
    p = _ruta(ruta)
    p.mkdir(parents=True, exist_ok=True)
    return f"Carpeta lista: {p}"


def mover(origen: str, destino: str) -> str:
    o, d = _ruta(origen), _ruta(destino)
    if not confirmar(f"mover {o} → {d}"):
        return "El usuario no lo permitió."
    shutil.move(str(o), str(d))
    return f"Movido a {d}"


def mandar_a_papelera(ruta: str) -> str:
    p = _ruta(ruta)
    if not confirmar(f"mandar a la Papelera {p}"):
        return "El usuario no lo permitió."
    send2trash(str(p))
    return f"{p} está en la Papelera (se puede recuperar)."


def abrir(objetivo: str) -> str:
    """Abre un archivo, carpeta, URL o programa con su app predeterminada."""
    if not confirmar(f"abrir {objetivo}"):
        return "El usuario no lo permitió."
    p = _ruta(objetivo)
    os.startfile(str(p) if p.exists() else objetivo)
    return f"Abierto: {objetivo}"


def ejecutar_powershell(comando: str) -> str:
    if not confirmar(f"ejecutar en PowerShell:\n      {comando}"):
        return "El usuario no lo permitió."
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command", comando],
        capture_output=True, text=True, timeout=120, cwd=HOME,
        creationflags=subprocess.CREATE_NO_WINDOW,  # sin ventana de consola emergente en la app
    )
    salida = (r.stdout + ("\n[stderr]\n" + r.stderr if r.stderr.strip() else "")).strip()
    return f"(código {r.returncode})\n{salida[:MAX_LECTURA]}" if salida else f"(código {r.returncode}, sin salida)"


# ── Obsidian ────────────────────────────────────────────────────────────────

def _boveda() -> Path:
    """La bóveda de Obsidian: OBSIDIAN_VAULT en .env, o la que Obsidian tenga abierta."""
    if os.getenv("OBSIDIAN_VAULT"):
        return Path(os.environ["OBSIDIAN_VAULT"])
    cfg = Path(os.environ.get("APPDATA", "")) / "obsidian" / "obsidian.json"
    vaults = json.loads(cfg.read_text(encoding="utf-8")).get("vaults", {}).values()
    abierta = next((v for v in vaults if v.get("open")), None) or next(iter(vaults), None)
    if not abierta:
        raise FileNotFoundError("No encontré ninguna bóveda de Obsidian.")
    return Path(abierta["path"])


def _notas():
    base = _boveda()
    for p in base.rglob("*.md"):
        if not any(parte.startswith(".") for parte in p.relative_to(base).parts):
            yield base, p


def _nota(nombre: str) -> Path:
    """Encuentra una nota por nombre (con o sin .md, sin importar mayúsculas ni carpeta)."""
    buscado = nombre.lower().removesuffix(".md")
    exactas, parciales = [], []
    for base, p in _notas():
        rel = str(p.relative_to(base)).lower().removesuffix(".md").replace("\\", "/")
        if p.stem.lower() == buscado or rel == buscado.replace("\\", "/"):
            exactas.append(p)
        elif buscado in p.stem.lower():
            parciales.append(p)
    if exactas or len(parciales) == 1:
        return (exactas or parciales)[0]
    if parciales:
        raise ValueError("Hay varias notas parecidas: " + ", ".join(p.stem for p in parciales[:10]))
    raise FileNotFoundError(f"No hay ninguna nota llamada «{nombre}».")


def buscar_en_notas(texto: str) -> str:
    texto_l = texto.lower()
    resultados = []
    for base, p in _notas():
        lineas = p.read_text(encoding="utf-8", errors="replace").splitlines()
        coincide = [l.strip() for l in lineas if texto_l in l.lower()]
        if coincide or texto_l in p.stem.lower():
            muestra = "\n".join(f"    · {l[:160]}" for l in coincide[:3])
            resultados.append(f"📝 {p.relative_to(base).with_suffix('')}" + (f"\n{muestra}" if muestra else ""))
        if len(resultados) >= 15:
            break
    return "\n".join(resultados) or f"Ninguna nota menciona «{texto}»."


def leer_nota(nombre: str) -> str:
    return leer_archivo(str(_nota(nombre)))


def notas_recientes(cantidad: int = 10) -> str:
    notas = sorted(_notas(), key=lambda bp: bp[1].stat().st_mtime, reverse=True)[:int(cantidad)]
    return "\n".join(f"📝 {p.relative_to(base).with_suffix('')}  ({datetime.fromtimestamp(p.stat().st_mtime):%d/%m %H:%M})"
                     for base, p in notas) or "La bóveda está vacía."


def escribir_en_nota(nombre: str, texto: str, modo: str = "agregar") -> str:
    """modo: 'agregar' al final de la nota (o crearla) o 'reemplazar' todo su contenido."""
    try:
        p = _nota(nombre)
    except FileNotFoundError:
        p = _boveda() / (nombre.removesuffix(".md") + ".md")
    existe = p.exists()
    accion = ("REEMPLAZAR todo el contenido de" if modo == "reemplazar" and existe
              else "agregar al final de" if existe else "crear")
    vista = "\n".join(f"        │ {l[:100]}" for l in texto.splitlines()[:8])
    if not confirmar(f"{accion} la nota «{p.stem}» de Obsidian:\n{vista}"):
        return "El usuario no lo permitió."
    p.parent.mkdir(parents=True, exist_ok=True)
    if modo == "reemplazar" or not existe:
        p.write_text(texto, encoding="utf-8")
    else:
        actual = p.read_text(encoding="utf-8")
        p.write_text(actual + ("" if actual.endswith("\n") else "\n") + texto + "\n", encoding="utf-8")
    return f"Listo: nota «{p.stem}»."


def ver_horario(dia: str = "hoy") -> str:
    return horario.horario_del_dia(dia)


def que_toca_ahora() -> str:
    return horario.que_toca_ahora()


# ── Catálogo ────────────────────────────────────────────────────────────────

def _s(**props):
    """Atajo para escribir esquemas: _s(ruta=("string", "desc", True))."""
    return {
        "type": "object",
        "properties": {k: {"type": t, "description": d} for k, (t, d, _) in props.items()},
        "required": [k for k, (_, _, req) in props.items() if req],
    }


HERRAMIENTAS = {
    "fecha_hora": (fecha_hora, "Fecha y hora actuales.", _s()),
    "listar_carpeta": (listar_carpeta, "Lista el contenido de una carpeta. Rutas relativas parten de la carpeta del usuario.",
                       _s(ruta=("string", "Carpeta, p. ej. 'Downloads' o 'C:/Users/gaelj/Documents'", False))),
    "buscar_archivos": (buscar_archivos, "Busca archivos por patrón glob de forma recursiva (máx. 50 resultados).",
                        _s(patron=("string", "Patrón, p. ej. '*.pdf' o '*tarea*'", True),
                           carpeta=("string", "Carpeta donde buscar (por defecto la del usuario)", False))),
    "leer_archivo": (leer_archivo, "Lee un archivo de texto.", _s(ruta=("string", "Ruta del archivo", True))),
    "escribir_archivo": (escribir_archivo, "Crea o sobrescribe un archivo de texto. Pide confirmación.",
                         _s(ruta=("string", "Ruta del archivo", True), contenido=("string", "Texto completo", True))),
    "crear_carpeta": (crear_carpeta, "Crea una carpeta (y las intermedias).", _s(ruta=("string", "Ruta", True))),
    "mover": (mover, "Mueve o renombra un archivo o carpeta. Pide confirmación.",
              _s(origen=("string", "Ruta actual", True), destino=("string", "Ruta nueva", True))),
    "mandar_a_papelera": (mandar_a_papelera, "Manda un archivo o carpeta a la Papelera de reciclaje. Pide confirmación.",
                          _s(ruta=("string", "Ruta", True))),
    "abrir": (abrir, "Abre un archivo, carpeta, URL o programa (p. ej. 'notepad', 'spotify:', 'https://…'). Pide confirmación.",
              _s(objetivo=("string", "Ruta, URL o nombre del programa", True))),
    "ejecutar_powershell": (ejecutar_powershell,
                            "Ejecuta un comando de PowerShell y devuelve la salida. Úsalo solo si ninguna otra herramienta sirve. Pide confirmación.",
                            _s(comando=("string", "Comando de PowerShell", True))),
    "ver_horario": (ver_horario,
                    "Horario completo de un día: escuela, trabajo, comida, gym, estudio. Úsala para cualquier pregunta "
                    "sobre mañana, otro día o una parte del día (\"¿qué me toca mañana en la mañana?\").",
                    _s(dia=("string", "'hoy', 'mañana' o un día de la semana", False))),
    "que_toca_ahora": (que_toca_ahora,
                       "SOLO para el momento actual: qué bloque toca en este instante y cuál sigue. "
                       "Para mañana u otro día usa ver_horario.", _s()),
    "buscar_en_notas": (buscar_en_notas, "Busca una palabra o frase dentro de las notas de Obsidian del usuario.",
                        _s(texto=("string", "Lo que hay que buscar", True))),
    "leer_nota": (leer_nota, "Lee una nota de Obsidian por su nombre (no hace falta la ruta).",
                  _s(nombre=("string", "Nombre de la nota", True))),
    "notas_recientes": (notas_recientes, "Lista las notas de Obsidian modificadas más recientemente.",
                        _s(cantidad=("integer", "Cuántas (por defecto 10)", False))),
    "escribir_en_nota": (escribir_en_nota,
                         "Agrega texto al final de una nota de Obsidian (la crea si no existe) o la reemplaza. Pide confirmación.",
                         _s(nombre=("string", "Nombre de la nota", True), texto=("string", "Texto en Markdown", True),
                            modo=("string", "'agregar' (por defecto) o 'reemplazar'", False))),
}


def ejecutar(nombre: str, args: dict) -> tuple[str, bool]:
    """Devuelve (resultado, es_error)."""
    if nombre not in HERRAMIENTAS:
        return f"Herramienta desconocida: {nombre}", True
    fn = HERRAMIENTAS[nombre][0]
    try:
        return str(fn(**(args or {}))), False
    except Exception as e:  # el error vuelve al modelo para que se corrija
        return f"Error: {type(e).__name__}: {e}", True


def para_claude() -> list[dict]:
    return [{"name": n, "description": d, "input_schema": s} for n, (_, d, s) in HERRAMIENTAS.items()]


def para_ollama() -> list[dict]:
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": s}}
            for n, (_, d, s) in HERRAMIENTAS.items()]
