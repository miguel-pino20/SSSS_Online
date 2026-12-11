#!/usr/bin/env python3
"""Prueba de descubrimiento de salas de SSSS mediante un proxy UDP local."""

import argparse
from contextlib import ExitStack, contextmanager
import hmac
import re
import secrets
import selectors
import socket
import time

from auxiliar_ssss import localizar_juego
from prueba_udp_directa import CODIGO, PUERTO, SERVIDOR, encontrar_rival

PUERTOS_JUEGO = {"A": 47584, "B": 47642}
PREFIJO = b"SSSS-UDP1"
SILENCIO_MAXIMO = 30
INTERVALO_ESTADO = 10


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


def empaquetar(clave, jugador, tipo, datos=b""):
    mensaje = PREFIJO + jugador + tipo + datos
    return hmac.digest(clave, mensaje, "sha256") + mensaje


def transportar(red, rival, local, puerto_juego, jugador, codigo):
    clave = bytes.fromhex(codigo)
    rol = jugador.encode("ascii")
    contrario = b"B" if rol == b"A" else b"A"
    anuncio = empaquetar(clave, rol, b"H")
    juego = ("127.0.0.1", puerto_juego)
    proximo = 0
    ultimo = time.monotonic()
    confirmado = False
    proximo_estado = float("inf")
    enviados = reenviados = descartados = 0

    with selectors.DefaultSelector() as selector:
        selector.register(red, selectors.EVENT_READ)
        selector.register(local, selectors.EVENT_READ)
        while True:
            ahora = time.monotonic()
            if ahora - ultimo >= SILENCIO_MAXIMO:
                raise OSError("El rival no respondió por UDP directo durante 30 segundos.")
            if ahora >= proximo:
                red.sendto(anuncio, rival)
                proximo = ahora + (3 if confirmado else 0.5)
            if ahora >= proximo_estado:
                print(f"UDP juego → rival: {enviados} | rival → puerto local: {reenviados}"
                      f" | descartados del lado local: {descartados}", flush=True)
                proximo_estado = ahora + INTERVALO_ESTADO
            espera = max(0, min(proximo, proximo_estado) - time.monotonic())
            for key, _ in selector.select(espera):
                sock = key.fileobj
                try:
                    datos, origen = sock.recvfrom(65535)
                except ConnectionResetError:
                    continue
                if sock is local:
                    if not confirmado:
                        continue
                    if origen == juego and len(datos) <= 65464:
                        red.sendto(empaquetar(clave, rol, b"D", datos), rival)
                        enviados += 1
                    else:
                        descartados += 1
                        if descartados == 1:
                            print(f"Primer UDP local descartado: origen {origen[0]}:{origen[1]}, "
                                  f"{len(datos)} bytes. Se espera {juego[0]}:{juego[1]} "
                                  "y hasta 65464 bytes.", flush=True)
                    continue
                if origen != rival:
                    continue
                firma, mensaje = datos[:32], datos[32:]
                cabecera = PREFIJO + contrario
                if (not mensaje.startswith(cabecera)
                        or not hmac.compare_digest(firma, hmac.digest(clave, mensaje, "sha256"))):
                    continue
                ultimo = time.monotonic()
                carga = mensaje[len(cabecera):]
                if carga == b"H" and not confirmado:
                    confirmado = True
                    proximo_estado = ultimo + INTERVALO_ESTADO
                    red.sendto(anuncio, rival)
                    print("UDP directo confirmado. Abre SSSS y prueba la búsqueda de sala.",
                          flush=True)
                    print(f"Auxiliar activo. Puerto UDP local de SSSS: {puerto_juego}. "
                          "Ctrl+C para terminar.", flush=True)
                elif confirmado and carga.startswith(b"D"):
                    local.sendto(carga[1:], juego)
                    reenviados += 1
                    if reenviados == 1:
                        print("Primer paquete UDP del rival reenviado al puerto local de SSSS.",
                              flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--servidor", default=SERVIDOR)
    parser.add_argument("--puerto", type=int, default=PUERTO)
    parser.add_argument("--juego", help="Carpeta que contiene SSSS.exe")
    parser.add_argument("--crear", action="store_true")
    parser.add_argument("--unirse", metavar="CODIGO")
    args = parser.parse_args()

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
            transportar(red, rival, local, puerto_juego, jugador, codigo)
    except (OSError, ValueError) as error:
        print(f"Error: {error}", flush=True)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nPrueba finalizada.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
