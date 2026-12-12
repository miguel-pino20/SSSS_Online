#!/usr/bin/env python3
"""Transporta paquetes cifrados de WireGuard por un enlace UDP directo."""
import argparse
import base64
import hmac
import ipaddress
import os
import secrets
import selectors
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from prueba_udp_directa import CODIGO, PUERTO, SERVIDOR, encontrar_rival


CARPETA_AUXILIAR = Path(__file__).resolve().parent
RUTA_GUARDADA = CARPETA_AUXILIAR / "ruta-del-juego.txt"
if getattr(sys, "frozen", False):
    from discord_cliente import archivo_sesion

    RUTA_GUARDADA = archivo_sesion().with_name(RUTA_GUARDADA.name)
INSTALACION_LINUX = (Path.home() / "Games/saint-seiya-soldiers-soul/drive_c/Games"
                     / "Saint Seiya Soldiers Soul")
IP_RIVAL = {"A": "10.203.75.2", "B": "10.203.75.1"}


def localizar_juego(ruta, *, requiere_settings=True):
    if ruta is None:
        if (Path.cwd() / "SSSS.exe").is_file():
            return Path.cwd()
        if RUTA_GUARDADA.is_file():
            ruta = RUTA_GUARDADA.read_text(encoding="utf-8").strip()
        elif (INSTALACION_LINUX / "SSSS.exe").is_file():
            return INSTALACION_LINUX
        else:
            ruta = input("Ruta de la carpeta que contiene SSSS.exe: ")
    carpeta = Path(ruta.strip().strip('"')).expanduser().resolve()
    if carpeta.name.lower() == "ssss.exe":
        carpeta = carpeta.parent
    if not (carpeta / "SSSS.exe").is_file():
        raise ValueError(f"No encontré SSSS.exe en {carpeta}. Usa Examinar para seleccionar la carpeta del juego.")
    if requiere_settings and not (carpeta / "steam_settings").is_dir():
        raise ValueError("Falta steam_settings. Selecciona la carpeta del juego en SSSS Online para prepararla.")
    RUTA_GUARDADA.parent.mkdir(parents=True, exist_ok=True)
    RUTA_GUARDADA.write_text(str(carpeta) + "\n", encoding="utf-8")
    return carpeta


def configurar_descubrimiento(carpeta, ip_rival):
    archivo = carpeta / "steam_settings" / "custom_broadcasts.txt"
    if archivo.with_name(archivo.name + ".antes-proxy").exists():
        raise OSError("Cierra Descubrir con Ctrl+C y verifica que se restauró la configuración.")
    destino = (str(ip_rival) + "\n").encode("ascii")
    if archivo.is_file():
        anterior = archivo.read_bytes()
        if anterior == destino:
            print(f"SSSS ya está configurado para {ip_rival}.", flush=True)
            return
        respaldo = archivo.with_suffix(".txt.antes-del-auxiliar")
        if not respaldo.exists():
            with respaldo.open("xb") as copia:
                copia.write(anterior)
    archivo.write_bytes(destino)
    print(f"Descubrimiento de SSSS configurado para {ip_rival}.", flush=True)


def generar_claves():
    wg = shutil.which("wg")
    if not wg and os.name == "nt":
        for variable in ("ProgramW6432", "ProgramFiles"):
            directorio = os.environ.get(variable)
            if directorio:
                candidato = Path(directorio) / "WireGuard" / "wg.exe"
                if candidato.is_file():
                    wg = str(candidato)
                    break
    if not wg:
        raise OSError("Instala WireGuard (Windows) o wireguard-tools (Linux) y vuelve a iniciar.")

    privada = subprocess.check_output([wg, "genkey"], text=True).strip()
    publica = subprocess.run([wg, "pubkey"], input=privada + "\n", text=True,
                             capture_output=True, check=True).stdout.strip()
    return privada, base64.b64decode(publica, validate=True)


def guardar_perfil(jugador, privada, publica_rival, proxy, puerto_wireguard):
    base = Path(os.environ["LOCALAPPDATA"]) if os.name == "nt" else Path(
        os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    )
    carpeta = base / "ssss-auxiliar" / jugador
    carpeta.mkdir(parents=True, exist_ok=True, mode=0o700)
    archivo = carpeta / "ssss.conf"
    ip_local = IP_RIVAL["B" if jugador == "A" else "A"]
    publica = base64.b64encode(publica_rival).decode("ascii")
    contenido = (f"[Interface]\nPrivateKey = {privada}\nAddress = {ip_local}/30\n"
                 f"ListenPort = {puerto_wireguard}\nMTU = 1280\n\n"
                 f"[Peer]\nPublicKey = {publica}\nAllowedIPs = {IP_RIVAL[jugador]}/32\n"
                 f"Endpoint = 127.0.0.1:{proxy}\nPersistentKeepalive = 5\n")
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=carpeta,
                                     delete=False) as temporal:
        ruta_temporal = Path(temporal.name)
        try:
            temporal.write(contenido)
            temporal.close()
            ruta_temporal.replace(archivo)
        finally:
            ruta_temporal.unlink(missing_ok=True)
    return archivo


def firma_sala(codigo, jugador, publica):
    datos = b"SSSS-WG1:" + jugador.encode("ascii") + publica
    return datos + hmac.digest(bytes.fromhex(codigo), datos, "sha256")


def transportar(red, rival, local, wireguard, codigo, jugador, publica, al_conectar):
    sonda = firma_sala(codigo, jugador, publica)
    contrario = "B" if jugador == "A" else "A"
    confirmado = False
    proxima_sonda = 0
    limite = time.monotonic() + 30

    with selectors.DefaultSelector() as selector:
        selector.register(red, selectors.EVENT_READ)
        selector.register(local, selectors.EVENT_READ)
        while True:
            ahora = time.monotonic()
            if not confirmado and ahora >= limite:
                raise OSError("No se abrió el enlace directo. Comprueba que ambos usan el ZIP actualizado.")
            if ahora >= proxima_sonda:
                red.sendto(sonda, rival)
                proxima_sonda = ahora + (5 if confirmado else 0.5)

            for key, _ in selector.select(max(0, proxima_sonda - time.monotonic())):
                sock = key.fileobj
                try:
                    datos, origen = sock.recvfrom(65535)
                except ConnectionResetError:
                    continue
                if sock is local:
                    if confirmado and origen == wireguard:
                        red.sendto(datos, rival)
                elif origen == rival:
                    if datos.startswith(b"SSSS-WG1:"):
                        publica_rival = datos[10:42]
                        if not confirmado and len(datos) == 74 and hmac.compare_digest(
                            datos, firma_sala(codigo, contrario, publica_rival)
                        ):
                            red.sendto(sonda, rival)
                            confirmado = True
                            al_conectar(publica_rival)
                    elif confirmado:
                        local.sendto(datos, wireguard)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--servidor", default=SERVIDOR)
    parser.add_argument("--puerto", type=int, default=PUERTO)
    parser.add_argument("--proxy", type=int, default=51821)
    parser.add_argument("--wireguard", type=int, default=51820)
    parser.add_argument("--juego", help="Carpeta de SSSS.exe")
    parser.add_argument("--crear", action="store_true")
    parser.add_argument("--unirse", metavar="CODIGO")
    parser.add_argument("--zerotier", metavar="IP_RIVAL",
                        help="Configura SSSS para la IP de ZeroTier del otro jugador")
    args = parser.parse_args()

    try:
        if args.zerotier:
            ip_rival = ipaddress.IPv4Address(args.zerotier)
            configurar_descubrimiento(localizar_juego(args.juego), ip_rival)
            return 0

        jugador = "A" if args.crear else "B" if args.unirse else input(
            "A para crear la sala del auxiliar o B para unirte: "
        ).strip().upper()
        if jugador not in ("A", "B"):
            parser.error("Elige A o B.")
        codigo = secrets.token_hex(12) if jugador == "A" else (
            args.unirse or input("Código de sala: ")
        ).strip().lower()
        if not CODIGO.fullmatch(codigo):
            parser.error("El código debe tener 24 caracteres hexadecimales.")

        carpeta = localizar_juego(args.juego)
        privada, publica = generar_claves()

        def preparar_partida(publica_rival):
            perfil = guardar_perfil(jugador, privada, publica_rival, args.proxy, args.wireguard)
            configurar_descubrimiento(carpeta, IP_RIVAL[jugador])
            print(f"UDP directo confirmado. Perfil generado en:\n{perfil}", flush=True)
            if os.name == "nt":
                print("Importa ese archivo en WireGuard y activa el túnel ssss.", flush=True)
            else:
                print(f'En otra terminal ejecuta: sudo wg-quick up "{perfil}"', flush=True)
            print("Mantén abierto el auxiliar. Abre SSSS después del handshake de WireGuard.",
                  flush=True)


        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as red, socket.socket(
            socket.AF_INET, socket.SOCK_DGRAM
        ) as local:
            local.bind(("127.0.0.1", args.proxy))
            red.bind(("0.0.0.0", 0))
            servidor = socket.gethostbyname(args.servidor), args.puerto
            if jugador == "A":
                print(f"Comparte este código con el jugador B: {codigo}", flush=True)
            rival = encontrar_rival(red, servidor, codigo, jugador)
            ipaddress.IPv4Address(rival[0])
            print("Rival localizado. Intentando abrir el enlace UDP…", flush=True)
            transportar(red, rival, local, ("127.0.0.1", args.wireguard), codigo,
                        jugador, publica, preparar_partida)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Error: {error}", flush=True)
        return 1
    except (KeyboardInterrupt, EOFError):
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
