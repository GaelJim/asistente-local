"""Ventana con el orbe 3D (three.js) que reacciona a la voz.

Un servidor local (solo 127.0.0.1) sirve la página de orbe/ y le manda el estado y el
volumen por Server-Sent Events. La ventana es Edge en modo aplicación.
"""
import json
import queue
import shutil
import subprocess
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CARPETA = Path(__file__).resolve().parent.parent / "orbe"
EDGE = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]


def abrir_ventana(url: str, ancho: int, alto: int):
    """Abre `url` en una ventana de Edge sin barras ni pestañas (o en el navegador, si no hay Edge)."""
    edge = shutil.which("msedge") or next((p for p in EDGE if Path(p).exists()), None)
    if edge:
        subprocess.Popen([edge, f"--app={url}", f"--window-size={ancho},{alto}"])
    else:
        webbrowser.open(url)


class _Manejador(SimpleHTTPRequestHandler):
    orbe = None  # se asigna en una subclase por instancia de Orbe

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.split("?")[0] != "/eventos":
            return super().do_GET()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        cola = self.orbe._suscribir()
        try:
            self._enviar(self.orbe._ultimo)  # que la ventana nueva arranque en el estado actual
            while True:
                try:
                    self._enviar(cola.get(timeout=10))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            self.orbe._desuscribir(cola)

    def _enviar(self, datos):
        self.wfile.write(f"data: {json.dumps(datos, ensure_ascii=False)}\n\n".encode("utf-8"))
        self.wfile.flush()


class Orbe:
    def __init__(self):
        self._colas, self._lock = set(), threading.Lock()
        self._ultimo = {"estado": "reposo"}
        manejador = partial(type("Manejador", (_Manejador,), {"orbe": self}), directory=str(CARPETA))
        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), manejador)  # puerto libre cualquiera
        self.servidor.daemon_threads = True
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.servidor.server_port}/"
        self.abrir()

    def abrir(self):
        abrir_ventana(self.url, ancho=460, alto=600)

    def estado(self, nombre: str):
        """reposo · escuchando · pensando · nube · hablando"""
        self._ultimo = {"estado": nombre}
        self._difundir({"estado": nombre, "nivel": 0})

    def nivel(self, valor: float):
        self._difundir({"nivel": round(max(0.0, min(1.0, valor)), 3)})

    def texto(self, texto: str):
        self._difundir({"texto": texto})

    def _difundir(self, datos):
        with self._lock:
            for cola in self._colas:
                try:
                    cola.put_nowait(datos)
                except queue.Full:
                    pass

    def _suscribir(self):
        cola = queue.Queue(maxsize=300)
        with self._lock:
            self._colas.add(cola)
        return cola

    def _desuscribir(self, cola):
        with self._lock:
            self._colas.discard(cola)


class OrbeNulo:
    """Cuando no hay ventana abierta: mismas llamadas, no hace nada."""
    def estado(self, nombre): pass
    def nivel(self, valor): pass
    def texto(self, texto): pass
