#!/usr/bin/env python3
"""Comprueba UDP directo entre dos equipos. Solo requiere Python 3."""

import argparse
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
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
REDES_PRIVADAS = tuple(IPv4Network(red) for red in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


@dataclass(frozen=True)
class RutaRival:
    publica: tuple
    local: tuple


def ip_privada(valor):
    try:
        ip = IPv4Address(valor)
    except ValueError:
        return None
    return str(ip) if any(ip in red for red in REDES_PRIVADAS) else None


def detectar_ip_local(servidor):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as consulta:
            consulta.connect(servidor)
            return ip_privada(consulta.getsockname()[0])
    except OSError:
        return None


def leer_ruta_local(valor):
    ip, separador, puerto = valor.partition(":")
    ip = ip_privada(ip)
    if not ip or not separador or not re.fullmatch(r"[0-9]{1,5}", puerto):
        return None
    numero = int(puerto)
    return (ip, numero) if 0 < numero <= 65535 else None


def ruta_local(destino, rival, locales):
    if destino[0] != rival[0] or destino not in locales or rival not in locales:
        return None
    if locales[destino] == locales[rival]:
        return None
    return locales[rival]


def registrar_grupo(grupos, codigo, accion, capacidad, origen, ahora, local=None):
    if not CODIGO.fullmatch(codigo) or accion not in ("H", "I") or capacidad not in (3, 4):
        return None
    if codigo not in grupos:
        if accion != "H" or len(grupos) >= 128:
            return f"W {codigo} 0 {capacidad}"
        grupos[codigo] = ahora + 105, capacidad, [origen], {}
    _, limite, jugadores, locales = grupos[codigo]
    if limite != capacidad or (accion == "H" and jugadores[0] != origen):
        return None
    if origen not in jugadores:
        if len(jugadores) >= limite:
            return f"F {codigo}"
        jugadores.append(origen)
    if local:
        locales.setdefault(origen, local)
    if len(jugadores) < limite:
        return f"W {codigo} {len(jugadores)} {limite}"
    destinos = []
    for ip, puerto in jugadores:
        direccion = f"{ip}:{puerto}"
        alternativa = ruta_local(origen, (ip, puerto), locales)
        if alternativa:
            direccion += f",{alternativa[0]}:{alternativa[1]}"
        destinos.append(direccion)
    puestos = " ".join(destinos)
    return f"M {codigo} {jugadores.index(origen)} {puestos}"


def actualizar_sala(salas, codigo, accion, total, origen, ahora, local):
    if not CODIGO.fullmatch(codigo) or accion not in ("H", "I", "X"):
        return
    if codigo not in salas:
        if accion != "H" or len(salas) >= 128:
            return
        salas[codigo] = total, {}
    capacidad, miembros = salas[codigo]
    if total != capacidad:
        return
    puesto = next((p for p, miembro in miembros.items() if miembro[0] == origen), None)
    if accion == "X":
        miembros.pop(puesto, None)
        return
    if puesto is None:
        puesto = next((p for p in PUESTOS[:total] if p not in miembros), None)
        if puesto is None:
            return f"F {codigo}"
    miembros[puesto] = origen, local, ahora
    locales = {direccion: candidata for direccion, candidata, _ in miembros.values() if candidata}
    destinos = []
    for p in PUESTOS[:total]:
        if p not in miembros:
            destinos.append("-")
            continue
        direccion = miembros[p][0]
        alternativa = ruta_local(origen, direccion, locales)
        texto = f"{direccion[0]}:{direccion[1]}"
        if alternativa:
            texto += f",{alternativa[0]}:{alternativa[1]}"
        destinos.append(texto)
    return " ".join(["R", codigo, puesto, *destinos])


def leer_miembros(datos, codigo, total):
    partes = datos.split()
    if len(partes) != total + 3 or partes[:2] != ["R", codigo] or partes[2] not in PUESTOS[:total]:
        return
    puesto = partes[2]
    rivales = {}
    for p, texto in zip(PUESTOS, partes[3:]):
        if texto == "-" or p == puesto:
            continue
        publica, _, privada = texto.partition(",")
        ip, puerto = publica.split(":")
        direccion = str(IPv4Address(ip)), int(puerto)
        local = leer_ruta_local(privada)
        rivales[p] = RutaRival(direccion, local) if local else direccion
    return puesto, rivales


def leer(sock, espera):
    sock.settimeout(max(0.001, espera))
    try:
        data, origen = sock.recvfrom(256)
        return data.decode("ascii").split(), origen
    except (socket.timeout, UnicodeError, ConnectionResetError):
        return [], None


def coordinar(sock):
    salas = {}
    abiertas = {}
    grupos = {}
    print(f"Escuchando UDP en {sock.getsockname()}", flush=True)
    while True:
        mensaje, origen = leer(sock, 1)
        ahora = time.monotonic()
        salas = {codigo: sala for codigo, sala in salas.items() if sala[0] > ahora}
        grupos = {codigo: sala for codigo, sala in grupos.items() if sala[0] > ahora}
        for codigo, (_, miembros) in list(abiertas.items()):
            for puesto, (_, _, visto) in list(miembros.items()):
                if ahora - visto > 45:
                    del miembros[puesto]
            if not miembros:
                del abiertas[codigo]
        if len(mensaje) in (4, 5) and mensaje[0] == "S" and mensaje[3] in ("3", "4"):
            local = leer_ruta_local(mensaje[4]) if len(mensaje) == 5 else None
            respuesta = actualizar_sala(abiertas, mensaje[1], mensaje[2], int(mensaje[3]),
                                        origen, ahora, local)
            if respuesta:
                sock.sendto(respuesta.encode("ascii"), origen)
            continue
        if len(mensaje) in (4, 5) and mensaje[0] == "G" and mensaje[3] in ("3", "4"):
            local = leer_ruta_local(mensaje[4]) if len(mensaje) == 5 else None
            respuesta = registrar_grupo(grupos, mensaje[1], mensaje[2], int(mensaje[3]),
                                        origen, ahora, local)
            if respuesta:
                sock.sendto(respuesta.encode("ascii"), origen)
            continue
        if len(mensaje) not in (3, 4) or mensaje[0] != "J" or mensaje[2] not in ("A", "B"):
            continue
        _, codigo, jugador = mensaje[:3]
        if not CODIGO.fullmatch(codigo) or (codigo not in salas and len(salas) >= 128):
            continue
        _, jugadores, locales = salas.setdefault(codigo, (ahora + 105, {}, {}))
        jugadores.setdefault(jugador, origen)
        if jugadores[jugador] != origen:
            continue
        local = leer_ruta_local(mensaje[3]) if len(mensaje) == 4 else None
        if local:
            locales.setdefault(origen, local)
        contrario = "B" if jugador == "A" else "A"
        if contrario in jugadores:
            # Solo se intercambian direcciones. El coordinador no reenvía las sondas.
            for destino, rival in ((jugador, contrario), (contrario, jugador)):
                ip, puerto = jugadores[rival]
                alternativa = ruta_local(jugadores[destino], jugadores[rival], locales)
                sufijo = f" {alternativa[0]}:{alternativa[1]}" if alternativa else ""
                sock.sendto(f"M {codigo} {ip} {puerto}{sufijo}".encode(), jugadores[destino])
        else:
            sock.sendto(f"W {codigo}".encode(), origen)


def encontrar_rival(sock, servidor, codigo, jugador, *, cancelado=None, al_contactar=None,
                    ip_local=None):
    sufijo = f" {ip_local}:{sock.getsockname()[1]}" if ip_local else ""
    consulta = f"J {codigo} {jugador}{sufijo}".encode()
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
        if len(mensaje) in (4, 5) and mensaje[0] == "M":
            publica = mensaje[2], int(mensaje[3])
            local = leer_ruta_local(mensaje[4]) if ip_local and len(mensaje) == 5 else None
            return RutaRival(publica, local) if local else publica
    if confirmado:
        raise OSError("El coordinador respondió, pero el otro jugador no entró en la sala.")
    raise OSError("El coordinador UDP no respondió. La conexión directa aún no se probó.")


def encontrar_grupo(sock, servidor, codigo, anfitrion, cancelar, informar, ip_local=None):
    capacidad, identificador = codigo.split("-", 1)
    total = int(capacidad)
    sufijo = f" {ip_local}:{sock.getsockname()[1]}" if ip_local else ""
    consulta = f"S {identificador} {'H' if anfitrion else 'I'} {capacidad}{sufijo}".encode()
    limite = time.monotonic() + 90
    while not cancelar() and time.monotonic() < limite:
        sock.sendto(consulta, servidor)
        respuesta, origen = leer(sock, 0.7)
        if origen != servidor:
            continue
        if respuesta == ["F", identificador]:
            raise OSError("La sala ya está llena.")
        miembros = leer_miembros(" ".join(respuesta), identificador, total)
        if miembros:
            return miembros[0], miembros[1], consulta
    if not cancelar():
        raise OSError("El coordinador no confirmó tu entrada en la sala.")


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
