"""Asistente local híbrido.

    python -m asistente --app   la app de ventana (orbe + chat)
    python -m asistente         la versión de consola
"""
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

AYUDA = """Modos de personalidad (en mayúsculas, antes de tu mensaje):
  /ANALYZE /DETAILED /RESEARCH /PLAN /DEBUG /COMPARE   → van a Claude en modo auto
  /BRIEF /TECH /ALERT /FOCUS                            → los resuelve el modelo local
Comandos:
  /modo auto     el modelo local responde y pasa lo difícil a Claude (por defecto si Claude está disponible)
  /modo local    solo el modelo local, nada sale de tu computadora
  /modo claude   todo lo responde Claude
  !mensaje       manda ese mensaje directo a Claude, en cualquier modo
  /voz           activa o desactiva hablar y escuchar (abre el orbe)
  /orbe          abre la ventana del orbe 3D
  /microfono     prueba tus micrófonos hablando y guarda el que mejor te escucha
  /nuevo         olvida la conversación
  /salir"""


def consola():
    from .nucleo import MODELO_LOCAL, Asistente, es_modo_personalidad
    from .orbe import Orbe, OrbeNulo

    sys.stdout.reconfigure(encoding="utf-8")
    a = Asistente()
    voz = None
    print(f"🤖 Asistente listo. Modelo local: {MODELO_LOCAL}. Modo: {a.modo}.")
    print(f"   Claude disponible vía {a.via}." if a.claude
          else "   (Sin Claude Code ni ANTHROPIC_API_KEY: funciono solo en local.)")
    print("   Escribe /ayuda para ver los comandos.\n")

    while True:
        try:
            texto = (voz.escuchar() if voz else input("tú › ")).strip().lstrip("﻿")
            if voz and texto and not texto.startswith("/"):
                print(f"tú › {texto}")
        except (EOFError, KeyboardInterrupt):
            break
        if not texto:
            continue

        if texto.startswith("/") and not es_modo_personalidad(texto):
            cmd, _, arg = texto.partition(" ")
            if cmd == "/salir":
                break
            elif cmd == "/nuevo":
                a.nuevo()
                print("   Conversación nueva.")
            elif cmd == "/modo":
                print("   " + a.poner_modo(arg.strip()))
            elif cmd == "/voz":
                if voz:
                    voz = None
                    print("   Voz desactivada.")
                else:
                    from .voz import Voz
                    voz = Voz()
                    if isinstance(a.orbe, OrbeNulo):
                        a.orbe = Orbe()
                    voz.orbe = a.orbe
                    print("   Voz activada. Para volver al teclado escribe /voz en lugar de presionar Enter.")
            elif cmd == "/microfono":
                from .voz import probar_microfonos
                elegido = probar_microfonos(Path(__file__).resolve().parent.parent / ".env")
                if voz and elegido is not None:
                    voz.microfono = elegido
            elif cmd == "/orbe":
                if isinstance(a.orbe, OrbeNulo):
                    a.orbe = Orbe()
                    if voz:
                        voz.orbe = a.orbe
                else:
                    a.orbe.abrir()  # por si cerraste la ventana
                print("   Orbe abierto.")
            else:
                print(AYUDA)
            continue

        frase = a.acuse(texto)
        print(f"asistente › {frase}")
        acuse = None
        if voz:  # se dice mientras el modelo piensa
            import threading
            acuse = threading.Thread(target=voz.decir, args=(frase,), kwargs={"cambiar_estado": False}, daemon=True)
            acuse.start()
        respuesta, _ = a.responder(texto)
        if acuse:
            acuse.join(timeout=5)
        print(f"\nasistente › {respuesta}\n")
        if voz:
            voz.decir(respuesta)  # pone el orbe en "hablando" y lo regresa a reposo
        else:
            a.orbe.texto(respuesta[:240])
            a.orbe.estado("reposo")


if __name__ == "__main__":
    if "--app" in sys.argv:
        from .app import main
        main()
    else:
        consola()
