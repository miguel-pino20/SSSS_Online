#!/usr/bin/env python3
"""Prueba de descubrimiento de salas de SSSS mediante un puente UDP y TCP directo."""

import argparse
import asyncio
import configparser
from contextlib import ExitStack, contextmanager
import secrets
import socket

from auxiliar_ssss import localizar_juego
from configuracion_juego import ajustar_conectividad, configurar_online
from partida_base import instalar_si_falta
from perfil_discord import escribir_perfil
from prueba_udp_directa import (
    CODIGO_SALA, PUERTO, SERVIDOR, detectar_ip_local, encontrar_grupo, encontrar_rival,
)

PUERTOS_JUEGO = {"A": 47584, "B": 47642, "C": 47700, "D": 47758}


def cambiar_puerto(contenido, puerto):
    return ajustar_conectividad(contenido, b"listen_port", str(puerto).encode("ascii"))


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


def abrir_proxy(stack, puerto):
    local = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    escucha_tcp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        escucha_tcp.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        escucha_tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    escucha_tcp.bind(("127.0.0.1", puerto))
    local.bind(("127.0.0.1", puerto))
    return local, escucha_tcp


def preparar_red(stack, carpeta, puerto, destinos):
    config = carpeta / "configs.main.ini"
    anterior = config.read_bytes() if config.exists() else b""
    configurado = cambiar_puerto(anterior, puerto)
    configurado = ajustar_conectividad(configurado, b"offline", b"0")
    configurado = ajustar_conectividad(configurado, b"disable_networking", b"0")
    stack.enter_context(ajuste_temporal(config, configurado))
    stack.enter_context(ajuste_temporal(carpeta / "custom_broadcasts.txt", destinos.encode("ascii")))


def preparar_config(stack, carpeta, puesto, rivales):
    destinos = "".join(f"127.0.0.1:{PUERTOS_JUEGO[rival]}\n" for rival in rivales)
    preparar_red(stack, carpeta, PUERTOS_JUEGO[puesto], destinos)


def preparar_partida(carpeta, online, informar):
    try:
        instalar_si_falta(carpeta, online)
    except (OSError, ValueError, configparser.Error) as error:
        informar("detalle", f"No se pudo instalar la partida base: {error}")


def ejecutar_lan(ruta_juego, cancelacion, informar):
    carpeta = localizar_juego(ruta_juego) / "steam_settings"
    if cancelacion.is_set():
        return
    informar("preparando", "Configurando SSSS para la red local…")
    configurar_online(carpeta)
    preparar_partida(carpeta, False, informar)
    with ExitStack() as stack:
        # Las direcciones de difusión de las interfaces las detecta el emulador.
        preparar_red(stack, carpeta, PUERTOS_JUEGO["A"], "")
        informar("lan_lista", "Abre SSSS. Una PC crea la sala y la otra la busca dentro del juego.")
        cancelacion.wait()


def ejecutar_sala(ruta_juego, jugador, codigo, host=SERVIDOR, puerto=PUERTO, *,
                  informar, cancelado=lambda: False, perfil=None):
    try:
        from transporte_directo import transportar, transportar_grupo
    except ModuleNotFoundError as error:
        if error.name not in {"aioquic", "cryptography"}:
            raise
        raise OSError("Instala las dependencias de Descubrir con "
                      "python -m pip install -r requirements-descubrir.txt.") from error

    carpeta = localizar_juego(ruta_juego) / "steam_settings"
    servidor = socket.gethostbyname(host), puerto

    with ExitStack() as stack:
        red = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        red.bind(("0.0.0.0", 0))
        if cancelado():
            return
        informar("preparando", "Configurando el perfil y los ajustes online de SSSS…")
        configurar_online(carpeta)
        preparar_partida(carpeta, True, informar)
        if perfil is not None:
            escribir_perfil(carpeta, perfil)
        if cancelado():
            return
        informar("buscando", "Contactando a SSSS Online…")
        ip_local = detectar_ip_local(servidor)
        if "-" in codigo:
            grupo = encontrar_grupo(red, servidor, codigo, jugador == "A", cancelado,
                                    informar, ip_local=ip_local)
            if grupo is None or cancelado():
                return
            puesto, rivales, consulta = grupo
            puestos = [p for p in "ABCD"[:int(codigo[0])] if p != puesto]
            proxies = {rival: abrir_proxy(stack, PUERTOS_JUEGO[rival]) for rival in puestos}
            preparar_config(stack, carpeta, puesto, puestos)
            asyncio.run(transportar_grupo(red, rivales, proxies, PUERTOS_JUEGO[puesto], puesto,
                                         codigo.split("-", 1)[1], servidor=servidor, consulta=consulta, informar=informar,
                                         cancelado=cancelado))
            return
        puesto_rival = "B" if jugador == "A" else "A"
        local, escucha_tcp = abrir_proxy(stack, PUERTOS_JUEGO[puesto_rival])
        preparar_config(stack, carpeta, jugador, [puesto_rival])
        rival = encontrar_rival(red, servidor, codigo, jugador, cancelado=cancelado,
                                al_contactar=lambda texto: informar("esperando", texto),
                                ip_local=ip_local)
        if rival is None or cancelado():
            return
        informar("conectando", "Rival localizado. Abriendo el enlace directo…")
        asyncio.run(transportar(red, rival, local, escucha_tcp, PUERTOS_JUEGO[jugador],
                               jugador, codigo, informar=informar, cancelado=cancelado))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--servidor", default=SERVIDOR)
    parser.add_argument("--puerto", type=int, default=PUERTO)
    parser.add_argument("--juego", help="Carpeta que contiene SSSS.exe")
    parser.add_argument("--crear", action="store_true")
    parser.add_argument("--unirse", metavar="CODIGO")
    parser.add_argument("--jugadores", type=int, choices=(2, 3, 4), default=2)
    args = parser.parse_args()

    try:
        jugador = "A" if args.crear else "B" if args.unirse else input(
            "A para crear la prueba o B para unirte: "
        ).strip().upper()
        if jugador not in ("A", "B"):
            parser.error("Elige A o B.")
        codigo = secrets.token_hex(12) if jugador == "A" else (
            args.unirse or input("Código de prueba: ")
        ).strip().lower()
        if jugador == "A" and args.jugadores > 2:
            codigo = f"{args.jugadores}-{codigo}"
        if not CODIGO_SALA.fullmatch(codigo):
            parser.error("El código debe tener 24 caracteres hexadecimales, con el prefijo de grupo si corresponde.")

        if jugador == "A":
            print(f"Comparte este código con B: {codigo}", flush=True)
        ejecutar_sala(args.juego, jugador, codigo, args.servidor, args.puerto,
                      informar=lambda estado, texto: print(texto, flush=True))
    except (OSError, ValueError) as error:
        print(f"Error: {error}", flush=True)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nPrueba finalizada.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
