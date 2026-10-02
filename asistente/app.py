"""App de ventana: el orbe y el chat en una sola ventana (Edge en modo aplicación).

Un servidor local (solo 127.0.0.1) sirve la página de orbe/, le manda eventos por Server-Sent
Events y recibe los mensajes, permisos y comandos por POST. Todo exige la clave de la sesión, que
viaja en el fragmento de la URL (#t=…): una página web ajena no puede conocerla, así que no puede
mandarle órdenes al asistente ni aprobar permisos.
"""
import json
import os
import queue
import secrets
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from collections import deque
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import herramientas
from .nucleo import MODELO_LOCAL, Asistente
from .orbe import abrir_ventana

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "orbe"
PUERTO = 47321
SESION = Path(tempfile.gettempdir()) / "asistente_app.json"  # puerto y clave de la instancia abierta
LIMITE_PERMISO = 15 * 60  # sin respuesta en 15 min, el permiso se niega


class _Manejador(SimpleHTTPRequestHandler):
    app = None  # se asigna en una subclase

    def log_message(self, *args):
        pass

    # ── utilidades ──
    def _host_valido(self):
        # Contra "DNS rebinding": solo se aceptan peticiones dirigidas a 127.0.0.1/localhost.
        return self.headers.get("Host", "") in (f"127.0.0.1:{self.app.puerto}", f"localhost:{self.app.puerto}")

    def _json(self, codigo, datos):
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    # ── GET ──
    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/hola":
            return self._json(200, {"app": "asistente"})
        if url.path in ("/eventos", "/api/microfonos"):
            if not self._host_valido() or parse_qs(url.query).get("t", [""])[0] != self.app.token:
                return self._json(403, {"error": "clave inválida"})
            if url.path == "/api/microfonos":
                return self._json(200, self.app.microfonos())
            return self._eventos()
        if url.path.startswith("/api/"):
            return self._json(404, {})
        return super().do_GET()  # archivos de orbe/

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _eventos(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        cola = self.app.conectar()
        try:
            while True:
                try:
                    datos = cola.get(timeout=10)
                    self.wfile.write(f"data: {json.dumps(datos, ensure_ascii=False)}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            self.app.desconectar(cola)

    # ── POST ──
    def do_POST(self):
        if not self._host_valido() or self.headers.get("X-Token") != self.app.token:
            return self._json(403, {"error": "clave inválida"})
        try:
            datos = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except json.JSONDecodeError:
            return self._json(400, {"error": "JSON inválido"})
        ruta = urlparse(self.path).path
        acciones = {
            "/api/mensaje": lambda: self.app.encolar_mensaje(str(datos.get("texto", ""))),
            "/api/permiso": lambda: self.app.resolver_permiso(str(datos.get("id")), bool(datos.get("permitir"))),
            "/api/modo": lambda: self.app.poner_modo(str(datos.get("modo"))),
            "/api/nuevo": self.app.nuevo,
            "/api/hablar": lambda: self.app.poner_hablar(bool(datos.get("valor"))),
            "/api/voz": lambda: self.app.voz_accion(str(datos.get("accion"))),
            "/api/microfono": lambda: self.app.poner_microfono(str(datos.get("nombre", ""))),
        }
        if ruta not in acciones:
            return self._json(404, {})
        resultado = acciones[ruta]()
        self._json(200, resultado if isinstance(resultado, dict) else {"ok": True})


class App:
    def __init__(self, servidor: ThreadingHTTPServer, token: str):
        self.servidor, self.token = servidor, token
        self.puerto = servidor.server_port
        self._colas, self._lock = set(), threading.Lock()
        self._ultima_conexion = time.time()
        self._hubo_conexion = False
        self.historial = deque(maxlen=400)  # solo en memoria: al cerrar la app, se olvida
        self.permisos = {}
        self.trabajo = queue.Queue()
        self.ocupado = False   # pensando la respuesta: aún no se puede mandar otro mensaje
        self.hablando = False  # leyendo la respuesta en voz alta: un mensaje nuevo o el micrófono la cortan
        self._hilo_voz = None
        self.grabando = False
        self.cargando_voz = False
        self._voz_lista = threading.Event()
        self._local = threading.local()  # por hilo: si sus avisos van al chat o solo al registro
        # Responde con voz salvo que se silencie con el botón (HABLAR_RESPUESTAS=0 en .env lo apaga al iniciar).
        self.hablar = os.getenv("HABLAR_RESPUESTAS", "1") == "1"
        self.voz = None
        self.estado_actual = "reposo"
        herramientas.PREGUNTAR = self.preguntar
        herramientas.AVISAR = self.avisar
        self.asistente = Asistente()
        self.asistente.orbe = self  # la app hace de orbe: estado(), nivel(), texto()
        threading.Thread(target=self._trabajar, daemon=True).start()
        threading.Thread(target=self._vigilar, daemon=True).start()
        if self.hablar:
            # La voz tarda ~15 s en cargar: se carga ya, para que la primera respuesta no espere.
            threading.Thread(target=self._asegurar_voz, daemon=True).start()

    # ── conexión con la página ──
    def conectar(self):
        cola = queue.Queue(maxsize=2000)
        cola.put(self._config())
        cola.put({"estado": self.estado_actual})
        for evento in list(self.historial):
            cola.put(evento)
        with self._lock:
            self._colas.add(cola)
            self._hubo_conexion = True
        return cola

    def desconectar(self, cola):
        with self._lock:
            self._colas.discard(cola)
            self._ultima_conexion = time.time()

    def _difundir(self, datos, guardar=False):
        if guardar:
            self.historial.append(datos)
        with self._lock:
            for cola in self._colas:
                try:
                    cola.put_nowait(datos)
                except queue.Full:
                    pass

    def _config(self):
        a = self.asistente
        return {"tipo": "config", "app": True, "modo": a.modo, "claude": bool(a.claude), "via": a.via,
                "modelo": MODELO_LOCAL, "hablar": self.hablar, "ocupado": self.ocupado,
                "hablando": self.hablando, "grabando": self.grabando, "cargando_voz": self.cargando_voz,
                "nombre": os.getenv("NOMBRE_USUARIO", "Gael")}

    def _enviar_config(self):
        self._difundir(self._config())

    def _vigilar(self):
        """Cierra la app cuando se cierra la ventana (o si la ventana nunca llegó a abrir)."""
        inicio = time.time()
        while True:
            time.sleep(2)
            with self._lock:
                abiertas, ultima, hubo = len(self._colas), self._ultima_conexion, self._hubo_conexion
            if abiertas == 0 and ((hubo and time.time() - ultima > 10) or (not hubo and time.time() - inicio > 120)):
                print("Ventana cerrada: apago el asistente.")
                SESION.unlink(missing_ok=True)
                os._exit(0)

    # ── el "orbe" ──
    def estado(self, nombre):
        self.estado_actual = nombre
        self._difundir({"estado": nombre, "nivel": 0})

    def nivel(self, valor):
        self._difundir({"nivel": round(max(0.0, min(1.0, valor)), 3)})

    def texto(self, texto):
        self._difundir({"texto": texto})

    # ── herramientas → chat ──
    def avisar(self, texto):
        print(texto)
        if getattr(self._local, "callado", False):
            return  # mensajes internos (p. ej. al cargar la voz): solo al registro, no al chat
        self._difundir({"tipo": "actividad", "texto": str(texto)}, guardar=True)

    def preguntar(self, accion: str) -> bool:
        pid = secrets.token_hex(6)
        evento = {"tipo": "permiso", "id": pid, "texto": accion, "resuelto": None}
        espera = threading.Event()
        self.permisos[pid] = {"evento": espera, "permitir": False, "registro": evento}
        self._difundir(evento, guardar=True)
        respondio = espera.wait(LIMITE_PERMISO)
        permitir = respondio and self.permisos[pid]["permitir"]
        evento["resuelto"] = permitir
        self._difundir({"tipo": "permiso_fin", "id": pid, "permitido": permitir})
        del self.permisos[pid]
        return permitir

    def resolver_permiso(self, pid, permitir):
        p = self.permisos.get(pid)
        if not p:
            return {"ok": False, "error": "Ese permiso ya no está pendiente."}
        p["permitir"] = permitir
        p["evento"].set()

    # ── acciones de la página ──
    def encolar_mensaje(self, texto):
        texto = texto.strip()
        if not texto:
            return {"ok": False}
        if self.ocupado:
            return {"ok": False, "error": "Espera a que termine de pensar la respuesta anterior."}
        if self.hablando and self.voz:
            self.voz.callar()  # interrumpe la voz: lo nuevo manda
        self.ocupado = True  # se marca aquí para que dos envíos rápidos no se encimen
        self._enviar_config()
        self.trabajo.put(("mensaje", texto))

    def poner_modo(self, modo):
        msg = self.asistente.poner_modo(modo)
        self._enviar_config()
        return {"ok": self.asistente.modo == modo, "mensaje": msg}

    def nuevo(self):
        self.asistente.nuevo()
        self.historial.clear()
        self._difundir({"tipo": "limpiar"})

    def poner_hablar(self, valor):
        self.hablar = valor
        if not valor and self.voz:
            self.voz.callar()  # si estaba hablando, se calla en ese momento
        self._enviar_config()
        if valor and not self.voz:
            threading.Thread(target=self._asegurar_voz, daemon=True).start()

    def microfonos(self):
        from .voz import listar_microfonos
        return {"lista": listar_microfonos(), "actual": os.getenv("MICROFONO", "")}

    def poner_microfono(self, nombre):
        from .voz import guardar_microfono, listar_microfonos
        lista = listar_microfonos()
        if nombre not in lista:
            return {"ok": False, "error": "Ese micrófono no existe."}
        guardar_microfono(nombre, RAIZ / ".env")
        if self.voz:
            self.voz.microfono = _indice_microfono(nombre)
        self.avisar(f"🎙️ Micrófono: {nombre}")

    def _asegurar_voz(self):
        with self._lock:
            if self.voz:
                return self.voz
            ya_cargando = self.cargando_voz
            self.cargando_voz = True
        if ya_cargando:
            # Otro hilo ya la está cargando (p. ej. la precarga al iniciar): se espera a que termine.
            self._voz_lista.wait(180)
            return self.voz
        self._enviar_config()
        try:
            from .voz import Voz
            self._local.callado = True  # "Cargando…", "Micrófono: …" no hacen falta en el chat
            try:
                voz = Voz()
            finally:
                self._local.callado = False
            voz.orbe = self
            self.voz = voz
            # Las confirmaciones ("Entendido, señor…") se generan ya, para que suenen sin demora.
            from .nucleo import ACUSES
            threading.Thread(target=voz.precalentar, args=([f for fs in ACUSES.values() for f in fs],),
                             daemon=True).start()
        except Exception as e:
            self.avisar(f"No pude cargar la voz: {type(e).__name__}: {e}")
        finally:
            self.cargando_voz = False
            self._voz_lista.set()
            self._enviar_config()
        return self.voz

    def voz_accion(self, accion):
        if accion == "iniciar":
            if self.ocupado or self.grabando:
                return {"ok": False}

            def iniciar():
                voz = self._asegurar_voz()
                if not voz:
                    return
                self._callar_y_esperar()  # si estaba hablando, se calla para escucharte
                try:
                    voz.iniciar_grabacion()
                    self.grabando = True
                except Exception as e:
                    self.avisar(f"No pude abrir el micrófono: {e}")
                self._enviar_config()

            threading.Thread(target=iniciar, daemon=True).start()
        elif accion == "terminar" and self.grabando:
            self.grabando = False
            self.ocupado = True
            self._enviar_config()
            self.trabajo.put(("voz", None))

    # ── la voz, en segundo plano ──
    def _hablar_en_fondo(self, texto):
        """Lee la respuesta sin bloquear: mientras habla se puede escribir o hablarle para interrumpir."""
        def correr():
            self.hablando = True
            self._enviar_config()
            try:
                self.voz.decir(texto)  # pone el orbe en "hablando" y lo regresa a reposo
            except Exception as e:
                self.avisar(f"No pude hablar: {e}")
            finally:
                self.hablando = False
                self._enviar_config()

        self._hilo_voz = threading.Thread(target=correr, daemon=True)
        self._hilo_voz.start()

    def _callar_y_esperar(self):
        """Corta la voz y espera a que suelte la bocina y el orbe antes de seguir."""
        if self.voz:
            self.voz.callar()
        if self._hilo_voz and self._hilo_voz.is_alive():
            self._hilo_voz.join(timeout=5)

    # ── el trabajo, de uno en uno ──
    def _trabajar(self):
        while True:
            tipo, texto = self.trabajo.get()
            try:
                self._callar_y_esperar()
                if tipo == "voz":
                    texto = self.voz.terminar_grabacion()
                    if not texto:
                        continue
                self._difundir({"tipo": "mensaje", "rol": "usuario", "texto": texto}, guardar=True)
                # Confirmación inmediata: se dice mientras el modelo ya está pensando, sin retrasarlo.
                frase = self.asistente.acuse(texto)
                self._difundir({"tipo": "acuse", "texto": frase}, guardar=True)
                acuse = None
                if self.hablar and self.voz:
                    acuse = threading.Thread(target=self.voz.decir, args=(frase,),
                                             kwargs={"cambiar_estado": False}, daemon=True)
                    acuse.start()
                respuesta, origen = self.asistente.responder(texto)
                self._difundir({"tipo": "mensaje", "rol": "asistente", "origen": origen, "texto": respuesta},
                               guardar=True)
                if acuse:
                    acuse.join(timeout=5)  # que termine la confirmación antes de leer la respuesta
                if self.hablar and self._asegurar_voz():
                    self._hablar_en_fondo(respuesta)
                else:
                    self.estado("reposo")
            except Exception as e:
                traceback.print_exc()
                self.avisar(f"Algo falló: {type(e).__name__}: {e}")
                self.estado("reposo")
            finally:
                self.ocupado = False
                self._enviar_config()


def _indice_microfono(nombre):
    import sounddevice as sd
    return next((i for i, d in enumerate(sd.query_devices())
                 if d["name"] == nombre and d["max_input_channels"] > 0
                 and sd.query_hostapis(d["hostapi"])["name"] == "MME"), None)


def _instancia_abierta():
    """Si ya hay una app corriendo, devuelve su URL."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PUERTO}/api/hola", timeout=2) as r:
            if json.loads(r.read()).get("app") == "asistente":
                datos = json.loads(SESION.read_text(encoding="utf-8"))
                return f"http://127.0.0.1:{datos['puerto']}/#t={datos['token']}"
    except Exception:
        pass
    return None


def main():
    # Con pythonw no hay consola: todo lo que se imprime va a asistente.log.
    if sys.stdout is None or "pythonw" in Path(sys.executable).name.lower():
        registro = open(RAIZ / "asistente.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = registro
    print(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} inicio de la app ===")

    url = _instancia_abierta()
    if url:
        abrir_ventana(url, ancho=1100, alto=760)
        return

    token = secrets.token_urlsafe(24)
    clase = type("Manejador", (_Manejador,), {})
    manejador = partial(clase, directory=str(CARPETA))
    try:
        servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO), manejador)
    except OSError:
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), manejador)  # el puerto lo usa otro programa
    servidor.daemon_threads = True
    app = App(servidor, token)
    clase.app = app
    SESION.write_text(json.dumps({"puerto": app.puerto, "token": token}), encoding="utf-8")
    if not os.getenv("ASISTENTE_SIN_VENTANA"):  # para pruebas: la página se abre aparte
        abrir_ventana(f"http://127.0.0.1:{app.puerto}/#t={token}", ancho=1100, alto=760)
    servidor.serve_forever()
