#!/usr/bin/env python3
"""Comprueba UDP directo entre dos equipos. Solo requiere Python 3."""

import argparse
import re
import secrets
import socket
import statistics
import time

SERVIDOR = "207.180.228.141"
PUERTO = 47601
CODIGO = re.compile(r"[0-9a-f]{24}")


def leer(sock, espera):
    sock.settimeout(max(0.001, espera))
    try:
        data, origen = sock.recvfrom(256)
        return data.decode("ascii").split(), origen
    except (socket.timeout, UnicodeError, ConnectionResetError):
        return [], None


def coordinar(sock):
    salas = {}
    print(f"Escuchando UDP en {sock.getsockname()}", flush=True)
    while True:
        mensaje, origen = leer(sock, 1)
        ahora = time.monotonic()
        salas = {codigo: sala for codigo, sala in salas.items() if sala[0] > ahora}
        if len(mensaje) != 3 or mensaje[0] != "J" or mensaje[2] not in ("A", "B"):
            continue
        _, codigo, jugador = mensaje
        if not CODIGO.fullmatch(codigo) or (codigo not in salas and len(salas) >= 128):
            continue
        _, jugadores = salas.setdefault(codigo, (ahora + 105, {}))
        jugadores.setdefault(jugador, origen)
        if jugadores[jugador] != origen:
            continue
        contrario = "B" if jugador == "A" else "A"
        if contrario in jugadores:
            # Solo se intercambian direcciones. El coordinador no reenvía las sondas.
            for destino, rival in ((jugador, contrario), (contrario, jugador)):
                ip, puerto = jugadores[rival]
                sock.sendto(f"M {codigo} {ip} {puerto}".encode(), jugadores[destino])
        else:
            sock.sendto(f"W {codigo}".encode(), origen)


def encontrar_rival(sock, servidor, codigo, jugador):
    consulta = f"J {codigo} {jugador}".encode()
    limite = time.monotonic() + 90
    confirmado = False
    while time.monotonic() < limite:
        sock.sendto(consulta, servidor)
        mensaje, origen = leer(sock, 0.7)
        if origen != servidor or mensaje[1:2] != [codigo]:
            continue
        if not confirmado:
            print("Coordinador contactado. Esperando al otro jugador…", flush=True)
            confirmado = True
        if len(mensaje) == 4 and mensaje[0] == "M":
            return mensaje[2], int(mensaje[3])
    if confirmado:
        raise OSError("El coordinador respondió, pero el otro jugador no entró en la sala.")
    raise OSError("El coordinador UDP no respondió. La conexión directa aún no se probó.")


def probar(sock, rival, codigo):
    enviados = {}
    rtt = {}
    recibidos = set()
    secuencias = {str(i) for i in range(24)}
    inicio = time.monotonic()
    limite = inicio + 13
    siguiente = inicio
    while (ahora := time.monotonic()) < limite:
        if ahora >= siguiente and len(enviados) < 24:
            numero = str(len(enviados))
            enviados[numero] = ahora
            sock.sendto(f"P {codigo} {numero}".encode(), rival)
            siguiente += 0.5

        espera = min(0.2, limite - ahora)
        if len(enviados) < 24:
            espera = min(espera, siguiente - ahora)
        mensaje, origen = leer(sock, espera)
        if origen != rival or len(mensaje) != 3 or mensaje[1] != codigo:
            continue
        accion, _, numero = mensaje
        if accion == "P" and numero in secuencias:
            recibidos.add(numero)
            sock.sendto(f"R {codigo} {numero}".encode(), rival)
        elif accion == "R" and numero in enviados:
            rtt.setdefault(numero, (time.monotonic() - enviados[numero]) * 1000)

    print(f"Sondas propias con respuesta directa: {len(rtt)}/{len(enviados)}")
    print(f"Sondas directas recibidas del otro jugador: {len(recibidos)}/24")
    if rtt:
        latencias = list(rtt.values())
        print(f"UDP directo confirmado. Ping mediano: {statistics.median(latencias):.0f} ms "
              f"(mínimo {min(latencias):.0f}, máximo {max(latencias):.0f}).")
        return 0
    print("UDP directo sin confirmar con este método y estas dos redes.")
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--servidor", default=SERVIDOR)
    parser.add_argument("--puerto", type=int, default=PUERTO)
    parser.add_argument("--coordinar", action="store_true", help="Modo servidor para el VPS")
    parser.add_argument("--crear", action="store_true", help="Crear la sala como jugador A")
    parser.add_argument("--unirse", metavar="CÓDIGO", help="Entrar en la sala como jugador B")
    args = parser.parse_args()

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            if args.coordinar:
                sock.bind(("0.0.0.0", args.puerto))
                coordinar(sock)
                return 0

            accion = "A" if args.crear else "B" if args.unirse else ""
            if not accion:
                accion = input("Escribe A para crear una sala o B para unirte: ").strip().upper()
            if accion not in ("A", "B"):
                parser.error("Elige A o B.")
            codigo = secrets.token_hex(12) if accion == "A" else (
                args.unirse or input("Código de sala: ")
            ).strip().lower()
            if not CODIGO.fullmatch(codigo):
                parser.error("El código debe tener 24 caracteres hexadecimales.")
            if accion == "A":
                print(f"Comparte este código con el jugador B: {codigo}", flush=True)

            servidor = socket.gethostbyname(args.servidor), args.puerto
            sock.bind(("0.0.0.0", 0))
            rival = encontrar_rival(sock, servidor, codigo, accion)
            print("Rival localizado. Probando UDP directo durante 13 segundos…", flush=True)
            return probar(sock, rival, codigo)
    except (OSError, ValueError) as error:
        print(f"Error: {error}")
        return 2
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
