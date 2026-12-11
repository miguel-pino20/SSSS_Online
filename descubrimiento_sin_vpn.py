#!/usr/bin/env python3
"""Prueba de descubrimiento de salas de SSSS mediante un puente UDP y TCP directo."""

import argparse
import asyncio
from contextlib import ExitStack, contextmanager
import re
import secrets
import socket

from auxiliar_ssss import localizar_juego
from prueba_udp_directa import CODIGO, PUERTO, SERVIDOR, encontrar_rival

PUERTOS_JUEGO = {"A": 47584, "B": 47642}


def cambiar_puerto(contenido, puerto):
    linea = f"listen_port={puerto}".encode("ascii")
    nueva_linea = b"\r\n" if b"\r\n" in contenido else b"\n"
    seccion = re.search(rb"(?im)^\[main::connectivity\][ \t]*(?=\r?$)", contenido)
    if seccion is None:
        return contenido.rstrip(b"\r\n") + nueva_linea * 2 + (
            b"[main::connectivity]" + nueva_linea + linea + nueva_linea
        )

    resto = contenido[seccion.end():]
    siguiente = re.search(rb"(?m)^\[", resto)
    fin = siguiente.start() if siguiente else len(resto)
    cuerpo = resto[:fin]
    cuerpo, cambios = re.subn(rb"(?im)^[ \t]*listen_port[ \t]*=[^\r\n]*", linea, cuerpo)
    if not cambios:
        cuerpo = nueva_linea + linea + cuerpo
        if not cuerpo.endswith(b"\n"):
            cuerpo += nueva_linea
    return contenido[:seccion.end()] + cuerpo + resto[fin:]


@contextmanager
def ajuste_temporal(archivo, contenido):
    respaldo = archivo.with_name(archivo.name + ".antes-proxy")
    if respaldo.exists():
        raise OSError(f"Quedó un respaldo pendiente. Restáuralo antes de continuar: {respaldo}")
    existia = archivo.exists()
    if existia:
        with respaldo.open("xb") as copia:
            copia.write(archivo.read_bytes())
    try:
        archivo.write_bytes(contenido)
        yield
    finally:
        if existia:
            respaldo.replace(archivo)
        else:
            archivo.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--servidor", default=SERVIDOR)
    parser.add_argument("--puerto", type=int, default=PUERTO)
    parser.add_argument("--juego", help="Carpeta que contiene SSSS.exe")
    parser.add_argument("--crear", action="store_true")
    parser.add_argument("--unirse", metavar="CODIGO")
    args = parser.parse_args()

    try:
        from transporte_directo import transportar
    except ModuleNotFoundError as error:
        if error.name not in {"aioquic", "cryptography"}:
            raise
        print("Instala las dependencias de Descubrir con Python 3.10 o posterior:",
              flush=True)
        print("Linux: python3 -m pip install -r requirements-descubrir.txt", flush=True)
        print("Windows: py -3 -m pip install -r requirements-descubrir.txt", flush=True)
        return 1

    try:
        jugador = "A" if args.crear else "B" if args.unirse else input(
            "A para crear la prueba o B para unirte: "
        ).strip().upper()
        if jugador not in PUERTOS_JUEGO:
            parser.error("Elige A o B.")
        codigo = secrets.token_hex(12) if jugador == "A" else (
            args.unirse or input("Código de prueba: ")
        ).strip().lower()
        if not CODIGO.fullmatch(codigo):
            parser.error("El código debe tener 24 caracteres hexadecimales.")

        carpeta = localizar_juego(args.juego) / "steam_settings"
        config = carpeta / "configs.main.ini"
        anterior = config.read_bytes() if config.exists() else b""
        puerto_juego = PUERTOS_JUEGO[jugador]
        puerto_rival = PUERTOS_JUEGO["B" if jugador == "A" else "A"]
        servidor = socket.gethostbyname(args.servidor), args.puerto

        with ExitStack() as stack:
            red = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            local = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            escucha_tcp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                escucha_tcp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                escucha_tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            escucha_tcp.bind(("127.0.0.1", puerto_rival))
            local.bind(("127.0.0.1", puerto_rival))
            red.bind(("0.0.0.0", 0))
            stack.enter_context(ajuste_temporal(config, cambiar_puerto(anterior, puerto_juego)))
            stack.enter_context(ajuste_temporal(
                carpeta / "custom_broadcasts.txt", f"127.0.0.1:{puerto_rival}\n".encode("ascii")
            ))
            if jugador == "A":
                print(f"Comparte este código con B: {codigo}", flush=True)
            rival = encontrar_rival(red, servidor, codigo, jugador)
            print("Rival localizado. Abriendo el enlace UDP directo…", flush=True)
            asyncio.run(transportar(red, rival, local, escucha_tcp, puerto_juego,
                                   jugador, codigo))
    except (OSError, ValueError) as error:
        print(f"Error: {error}", flush=True)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nPrueba finalizada.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
