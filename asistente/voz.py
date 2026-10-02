"""Voz 100% local: Whisper para escuchar; Kokoro (o las voces de Windows) para hablar."""
import os
import queue
import re
import threading
import time
import traceback
from pathlib import Path

import comtypes.client
import numpy as np
import sounddevice as sd

from .herramientas import avisar

TASA = 16_000
KOKORO = Path(__file__).resolve().parent.parent / "kokoro"


def elegir_microfono():
    """MICROFONO en .env (parte del nombre) o, si no, el que capte más sonido ambiente.

    El predeterminado de Windows puede ser un dispositivo sin micrófono real que solo graba silencio.
    """
    entradas = [(i, d["name"]) for i, d in enumerate(sd.query_devices())
                if d["max_input_channels"] > 0 and sd.query_hostapis(d["hostapi"])["name"] == "MME"
                and "mapper" not in d["name"].lower() and "asignador" not in d["name"].lower()]
    deseado = os.getenv("MICROFONO", "").strip().lower()
    if deseado:
        for i, nombre in entradas:
            if deseado in nombre.lower():
                avisar(f"Micrófono: {nombre}")
                return i
        avisar(f"No encontré el micrófono «{deseado}»; busco uno que funcione.")
    mejor, mejor_rms = None, -1.0
    for i, nombre in entradas:
        try:
            a = sd.rec(TASA // 2, samplerate=TASA, channels=1, dtype="float32", device=i)
            sd.wait()
            rms = float(np.sqrt((a ** 2).mean()))
        except Exception:
            continue
        if rms > mejor_rms:
            mejor, mejor_rms = i, rms
    if mejor is not None:
        avisar(f"Micrófono: {sd.query_devices(mejor)['name']}")
    return mejor


def _hora(h: str, m: str) -> str:
    h, m = int(h), int(m)
    resto = {0: "", 15: " y cuarto", 30: " y media", 45: " y 45"}.get(m, f" y {m}")
    return f"{h}{resto}"


def para_voz(texto: str) -> str:
    """Convierte la respuesta (Markdown) en texto que suene natural al leerlo en voz alta."""
    t = re.sub(r"```.*?```", " ", texto, flags=re.S)                    # bloques de código: no se leen
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)                       # [texto](enlace) → texto
    t = re.sub(r"https?://\S+", "el enlace", t)
    t = re.sub(r"[^\w\s.,;:¿?¡!()'\"%°/+\-–—…|*_`~#>\[\]áéíóúüñÁÉÍÓÚÜÑ]", " ", t)  # emojis y símbolos raros
    lineas, fila_anterior = [], False
    for linea in t.splitlines():
        s = linea.strip()
        if re.fullmatch(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?", s):  # separador de tabla |---|---|
            if fila_anterior and lineas:
                lineas.pop()  # la fila de arriba era el encabezado ("Día, Hora…"): en voz no aporta
            continue
        fila_anterior = s.startswith("|") or s.count("|") >= 2
        if fila_anterior:                                                # fila de tabla → "a, b, c."
            s = ", ".join(c.strip() for c in s.strip("|").split("|") if c.strip())
        s = re.sub(r"^#{1,6}\s*", "", s)                                 # encabezados
        s = re.sub(r"^([-*+•]|\d+[.)])\s+", "", s)                       # viñetas y numeración
        s = re.sub(r"^>\s*", "", s)                                      # citas
        if s and not re.search(r"[.!?…:;,]$", s):
            s += "."                                                      # cada renglón con su pausa
        lineas.append(s)
    t = "\n".join(l for l in lineas if l)
    # Horas: "07:00–07:30" → "de 7 a 7 y media"; "20:15" → "20 y cuarto" (24 h: sin confundir mañana y noche).
    rango = r"\b(\d{1,2}):(\d{2})\s*[–—-]\s*(\d{1,2}):(\d{2})\b"
    # Si después del rango viene una palabra ("07:00–07:30 Despertar"), va una pausa en medio.
    t = re.sub(rango + r"(?=[ \t]+[^\W\d_])", lambda m: f"de {_hora(m[1], m[2])} a {_hora(m[3], m[4])},", t)
    t = re.sub(rango, lambda m: f"de {_hora(m[1], m[2])} a {_hora(m[3], m[4])}", t)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\b", lambda m: _hora(m[1], m[2]), t)
    t = re.sub(r"\[([^\]]*)\]", r"\1", t)                                # [clase] → clase
    t = re.sub(r"[*_`~#|>]", "", t)                                      # marcas de Markdown sueltas
    return re.sub(r"[ \t]+", " ", t).strip()


def listar_microfonos() -> list[str]:
    return [d["name"] for d in sd.query_devices()
            if d["max_input_channels"] > 0 and sd.query_hostapis(d["hostapi"])["name"] == "MME"
            and "mapper" not in d["name"].lower() and "asignador" not in d["name"].lower()]


def guardar_microfono(nombre: str, archivo_env: Path):
    """Guarda MICROFONO en .env (reemplaza la línea si ya existe)."""
    lineas = archivo_env.read_text(encoding="utf-8").splitlines() if archivo_env.exists() else []
    lineas = [l for l in lineas if not l.startswith("MICROFONO=")] + [f"MICROFONO={nombre}"]
    archivo_env.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    os.environ["MICROFONO"] = nombre


def probar_microfonos(archivo_env: Path):
    """Graba 3 s de cada micrófono mientras el usuario habla y guarda el que más lo escuchó."""
    entradas = [(i, d["name"]) for i, d in enumerate(sd.query_devices())
                if d["max_input_channels"] > 0 and sd.query_hostapis(d["hostapi"])["name"] == "MME"
                and "mapper" not in d["name"].lower() and "asignador" not in d["name"].lower()]
    resultados = []
    for i, nombre in entradas:
        input(f"\n   🎙️  Probando «{nombre}». Presiona Enter y habla normal durante 3 segundos…")
        try:
            a = sd.rec(3 * TASA, samplerate=TASA, channels=1, dtype="float32", device=i)
            sd.wait()
            pico = float(np.abs(a).max())
        except Exception as e:
            print(f"      No se pudo usar: {e}")
            continue
        barra = "█" * int(min(1.0, pico * 4) * 30)
        print(f"      Volumen: {barra or '(nada)'} {pico:.3f}")
        resultados.append((pico, i, nombre))
    if not resultados or max(resultados)[0] < 0.02:
        print("\n   Ningún micrófono te escuchó. Revisa en Windows que no estén silenciados.")
        return None
    pico, i, nombre = max(resultados)
    guardar_microfono(nombre, archivo_env)
    print(f"\n   ✅ Usaré «{nombre}» (lo guardé en .env).")
    return i


class Voz:
    def __init__(self, modelo_whisper: str = "small"):
        from faster_whisper import WhisperModel
        from .orbe import OrbeNulo

        self.orbe = OrbeNulo()  # main lo reemplaza por el orbe real
        self._callar = threading.Event()  # el botón de silencio lo activa para cortar la voz
        self.microfono = elegir_microfono()
        avisar("Cargando el reconocimiento de voz…")
        # En CPU para dejar la tarjeta de video libre para el modelo de Ollama.
        self.whisper = WhisperModel(modelo_whisper, device="cpu", compute_type="int8")
        self.kokoro = None
        modelo, voces = KOKORO / "kokoro-v1.0.onnx", KOKORO / "voices-v1.0.bin"
        if modelo.exists() and voces.exists():
            from kokoro_onnx import Kokoro
            self.kokoro = Kokoro(str(modelo), str(voces))
            self.voz_kokoro = os.getenv("VOZ_KOKORO", "ef_dora")
            self.velocidad = float(os.getenv("VELOCIDAD_VOZ", "1.0"))
            avisar(f"Voz: Kokoro {self.voz_kokoro}")
            return
        avisar("No encontré el modelo de Kokoro; uso la voz de Windows.")
        # SAPI directo: pyttsx3 a veces se salta el audio desde la segunda frase.
        self.tts = comtypes.client.CreateObject("SAPI.SpVoice")
        voces = self.tts.GetVoices()
        espanol = [voces.Item(i) for i in range(voces.Count) if "spanish" in voces.Item(i).GetDescription().lower()]
        if espanol:
            self.tts.Voice = espanol[0]
        else:
            avisar("No hay voz en español instalada en Windows; usaré la predeterminada.")
        self.tts.Rate = 1  # -10 a 10

    def escuchar(self) -> str:
        """Versión de consola: Enter para empezar, Enter para terminar."""
        escrito = input("🎙️  Enter para hablar (o escribe un comando) › ").strip()
        if escrito:
            return escrito
        self.iniciar_grabacion()
        input("   🔴 Grabando. Presiona Enter cuando termines.")
        return self.terminar_grabacion()

    def iniciar_grabacion(self):
        self._grabacion = []  # pedazos de audio del micrófono (no confundir con _trozos, el método)

        def al_grabar(datos, *_):
            self._grabacion.append(datos.copy())
            self.orbe.nivel(min(1.0, float(np.sqrt((datos ** 2).mean())) * 20))

        self.orbe.estado("escuchando")
        self._flujo = sd.InputStream(samplerate=TASA, channels=1, dtype="float32", device=self.microfono,
                                     blocksize=TASA // 30, callback=al_grabar)  # ~30 niveles por segundo
        self._flujo.start()

    def terminar_grabacion(self) -> str:
        """Detiene la grabación y devuelve lo que entendió ("" si no entendió nada; ya avisó por qué)."""
        self._flujo.stop()
        self._flujo.close()
        self.orbe.estado("pensando")
        audio = np.concatenate(self._grabacion)[:, 0] if self._grabacion else np.zeros(0, dtype="float32")
        pico = float(np.abs(audio).max()) if len(audio) else 0.0
        if len(audio) < TASA // 2:
            texto = ""
            avisar("🙉 La grabación fue muy corta: empieza a grabar, habla y luego detenla.")
        elif pico < 0.01:
            texto = ""
            avisar(f"🙉 No llegó sonido del micrófono ({sd.query_devices(self.microfono)['name']}). "
                   "Revisa que no esté silenciado o elige otro.")
        else:
            segmentos, _ = self.whisper.transcribe(audio, language="es", vad_filter=True)
            texto = " ".join(s.text.strip() for s in segmentos).strip()
            if not texto:
                avisar("🙉 Grabé sonido pero no reconocí palabras. Intenta hablar más cerca o más fuerte.")
        if not texto:
            self.orbe.estado("reposo")
        return texto

    def _animar(self, audio, tasa):
        """Manda al orbe el volumen de `audio` al ritmo en que se reproduce."""
        paso = tasa // 30
        n = len(audio) // paso
        if n == 0:
            return
        rms = np.sqrt((audio[: n * paso].reshape(n, paso).astype("float32") ** 2).mean(axis=1))
        rms = rms / (rms.max() + 1e-9)

        def correr():
            inicio = time.perf_counter()
            for i, valor in enumerate(rms):
                if self._callar.is_set():
                    break
                self.orbe.nivel(float(valor))
                espera = inicio + (i + 1) * paso / tasa - time.perf_counter()
                if espera > 0:
                    time.sleep(espera)

        threading.Thread(target=correr, daemon=True).start()

    _FRASES = re.compile(r"(?<=[.!?…:;])\s+|\n+")
    MAX_TROZO = 160  # caracteres: trozos cortos = empieza a hablar antes y no hay pausas largas

    def _trozos(self, texto: str) -> list[str]:
        """Divide el texto (ya preparado con para_voz) en frases cortas para generarlas una tras otra."""
        trozos = []
        for frase in self._FRASES.split(texto):
            frase = frase.strip()
            # Sin letras ni números no hay nada que pronunciar (Kokoro daría error).
            if not re.search(r"\w", frase):
                continue
            while len(frase) > self.MAX_TROZO:  # frases muy largas: se cortan en una coma
                corte = frase.rfind(", ", 0, self.MAX_TROZO)
                corte = corte + 1 if corte > 40 else self.MAX_TROZO
                trozos.append(frase[:corte].strip())
                frase = frase[corte:].strip()
            if frase:
                trozos.append(frase)
        return trozos

    def _audio(self, frase: str):
        """Genera el audio de una frase; las cortas (las confirmaciones) se guardan para sonar al instante."""
        cache = self.__dict__.setdefault("_cache", {})
        if frase in cache:
            return cache[frase]
        resultado = self.kokoro.create(frase, voice=self.voz_kokoro, speed=self.velocidad, lang="es")
        if len(frase) <= 60:
            cache[frase] = resultado
        return resultado

    def precalentar(self, textos):
        """Genera de antemano el audio de frases que se dirán seguido (p. ej. "Entendido, señor.")."""
        if self.kokoro:
            for texto in textos:
                for frase in self._trozos(para_voz(texto)):
                    self._audio(frase)

    def decir(self, texto: str, cambiar_estado: bool = True):
        """Lee `texto`. Con cambiar_estado=False no toca el color del orbe (para la confirmación mientras piensa)."""
        limpio = para_voz(texto)
        if not limpio:
            return
        self._callar.clear()
        if cambiar_estado:
            self.orbe.estado("hablando")
        if self.kokoro:
            # Un hilo genera las frases por adelantado mientras suena la actual: no hay pausas entre frases.
            listas = queue.Queue(maxsize=4)

            def producir():
                try:
                    for frase in self._trozos(limpio):
                        if self._callar.is_set():
                            break
                        try:
                            audio = self._audio(frase)
                        except Exception as e:  # una frase rara no detiene toda la lectura
                            print(f"No pude decir {frase!r}: {e}")
                            continue
                        while not self._callar.is_set():
                            try:
                                listas.put((frase, audio), timeout=0.2)
                                break
                            except queue.Full:
                                pass
                except Exception:
                    traceback.print_exc()
                finally:
                    # Pase lo que pase, avisa que terminó: si no, la lectura se quedaría esperando para siempre.
                    while not self._callar.is_set():
                        try:
                            listas.put(None, timeout=0.2)
                            break
                        except queue.Full:
                            pass

            threading.Thread(target=producir, daemon=True).start()
            while not self._callar.is_set():
                try:
                    siguiente = listas.get(timeout=0.2)
                except queue.Empty:
                    continue
                if siguiente is None:
                    break
                frase, (audio, tasa) = siguiente
                sd.play(audio, tasa)
                self.orbe.texto(frase)
                self._animar(audio, tasa)
                sd.wait()  # sd.stop() (callar) la suelta al instante
        else:
            self.orbe.texto(limpio[:240])
            self.tts.Speak(limpio)  # síncrono: regresa cuando termina de hablar
        if cambiar_estado:
            self.orbe.estado("reposo")

    def callar(self):
        """Corta la voz al instante (la llama el botón de silencio desde otro hilo)."""
        self._callar.set()
        sd.stop()
