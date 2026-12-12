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
CODIGO_SALA = re.compile(r"(?:[34]-)?[0-9a-f]{24}")
PUESTOS = "ABCD"


def registrar_grupo(grupos, codigo, accion, capacidad, origen, ahora):
    if not CODIGO.fullmatch(codigo) or accion not in ("H", "I") or capacidad not in (3, 4):
        return None
    if codigo not in grupos:
        if accion != "H" or len(grupos) >= 128:
            return f"W {codigo} 0 {capacidad}"
        grupos[codigo] = ahora + 105, capacidad, [origen]
    _, limite, jugadores = grupos[codigo]
    if limite != capacidad or (accion == "H" and jugadores[0] != origen):
        return None
    if origen not in jugadores:
        if len(jugadores) >= limite:
            return f"F {codigo}"
        jugadores.append(origen)
    if len(jugadores) < limite:
        return f"W {codigo} {len(jugadores)} {limite}"
    puestos = " ".join(f"{ip}:{puerto}" for ip, puerto in jugadores)
    return f"M {codigo} {jugadores.index(origen)} {puestos}"


def leer(sock, espera):
    sock.settimeout(max(0.001, espera))
    try:
        data, origen = sock.recvfrom(256)
        return data.decode("ascii").split(), origen
    except (socket.timeout, UnicodeError, ConnectionResetError):
        return [], None


def coordinar(sock):
    salas = {}
    grupos = {}
    print(f"Escuchando UDP en {sock.getsockname()}", flush=True)
    while True:
        mensaje, origen = leer(sock, 1)
        ahora = time.monotonic()
        salas = {codigo: sala for codigo, sala in salas.items() if sala[0] > ahora}
        grupos = {codigo: sala for codigo, sala in grupos.items() if sala[0] > ahora}
        if len(mensaje) == 4 and mensaje[0] == "G" and mensaje[3] in ("3", "4"):
            respuesta = registrar_grupo(grupos, mensaje[1], mensaje[2], int(mensaje[3]),
                                        origen, ahora)
            if respuesta:
                sock.sendto(respuesta.encode("ascii"), origen)
            continue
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


def encontrar_rival(sock, servidor, codigo, jugador, *, cancelado=None, al_contactar=None):
    consulta = f"J {codigo} {jugador}".encode()
    limite = time.monotonic() + 90
    confirmado = False
    while time.monotonic() < limite:
        if cancelado is not None and cancelado():
            return None
        sock.sendto(consulta, servidor)
        mensaje, origen = leer(sock, 0.7)
        if origen != servidor or mensaje[1:2] != [codigo]:
            continue
        if not confirmado:
            mensaje_estado = "Coordinador contactado. Esperando al otro jugador…"
            if al_contactar is None:
                print(mensaje_estado, flush=True)
            else:
                al_contactar(mensaje_estado)
            confirmado = True
        if len(mensaje) == 4 and mensaje[0] == "M":
            return mensaje[2], int(mensaje[3])
    if confirmado:
        raise OSError("El coordinador respondió, pero el otro jugador no entró en la sala.")
    raise OSError("El coordinador UDP no respondió. La conexión directa aún no se probó.")


def encontrar_grupo(sock, servidor, codigo, anfitrion, cancelar, informar):
    capacidad, identificador = codigo.split("-", 1)
    total = int(capacidad)
    consulta = f"G {identificador} {'H' if anfitrion else 'I'} {capacidad}".encode()
    limite = time.monotonic() + 90
    ultimo = None
    while not cancelar() and time.monotonic() < limite:
        sock.sendto(consulta, servidor)
        respuesta, origen = leer(sock, 0.7)
        if origen != servidor or respuesta[1:2] != [identificador]:
            continue
        if respuesta[0] == "F":
            raise OSError("La sala ya está llena.")
        if respuesta[0] == "W" and len(respuesta) == 4 and respuesta[2] != ultimo:
            ultimo = respuesta[2]
            informar("ocupacion", int(ultimo))
            informar("esperando", f"Esperando jugadores ({ultimo}/{total})…")
        if respuesta[0] == "M" and len(respuesta) == total + 3:
            indice = int(respuesta[2])
            if not 0 <= indice < total:
                continue
            rivales = {}
            for i, direccion in enumerate(respuesta[3:]):
                ip, puerto = direccion.split(":")
                socket.inet_aton(ip)
                if i != indice:
                    rivales[PUESTOS[i]] = (ip, int(puerto))
            informar("ocupacion", total)
            informar("conectando", f"{total} jugadores en la sala. Abriendo enlaces directos…")
            return PUESTOS[indice], rivales
    if not cancelar():
        raise OSError(f"No se reunieron los {total} jugadores antes de que cerrara la sala.")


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
