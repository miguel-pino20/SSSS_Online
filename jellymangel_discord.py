"""API de perfiles de SSSS. Escucha localmente detrás del proxy HTTPS."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict, dataclass, field
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import os
import re
import secrets
import sqlite3
import sys
from threading import Lock
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.error import HTTPError
from urllib.request import Request

from perfil_discord import (
    BASE_STEAMID, MAX_CUENTA_STEAM, PerfilDiscord, abrir_https, nombre_para_juego,
    validar_url_api,
)

API_DISCORD = "https://discord.com/api/v10"
INICIO_DISCORD = "https://discord.com/oauth2/authorize"
RETORNO = "/v1/discord/retorno"
VIGENCIA = 300
AGENTE_DISCORD = "SSSS Online (https://jellymangel.ddns.net/ssss, 1.0)"
VIGENCIA_SESION = 30 * 24 * 60 * 60
VIGENCIA_SALA = 22
VIGENCIA_RESERVA = 25
VIGENCIA_RESERVA_GRUPO = 100
VIGENCIA_INVITADO = 45
VIGENCIA_TRASPASO = 90
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
CODIGO_SALA = re.compile(r"(?:[34]-)?[0-9a-f]{24}")


def pagina_discord(titulo, mensaje):
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(titulo)} · SSSS Online</title>
<style>
  :root {{ color-scheme: dark; font-family: system-ui, sans-serif; }}
  body {{ margin: 0; min-height: 100svh; display: grid; place-items: center;
          background: #0b1220; color: #f1f5f9; }}
  main {{ box-sizing: border-box; width: min(36rem, calc(100% - 2rem));
          padding: clamp(1.5rem, 5vw, 3rem); background: #172338;
          border: 1px solid #364c6a; border-radius: 1rem; }}
  header {{ color: #a9caff; font-weight: 700; }}
  h1 {{ margin: .75rem 0; }}
  p {{ margin: 0; line-height: 1.6; color: #d8e3f1; }}
</style>
</head>
<body>
<main>
<header>SSSS Online</header>
<h1>{escape(titulo)}</h1>
<p>{escape(mensaje)}</p>
</main>
</body>
</html>"""


class ErrorAPI(Exception):
    def __init__(self, codigo, mensaje):
        super().__init__(mensaje)
        self.codigo = codigo


@dataclass
class Vinculacion:
    expira: float
    estado: str
    perfil: PerfilDiscord | None = None
    error: str | None = None


@dataclass
class SalaPublica:
    id: str
    codigo: str
    expira: float
    anfitrion: str
    jugadores: int
    reserva: str = ""
    vence_reserva: float = 0
    invitado: str = ""
    invitado_hasta: float = 0
    preparando: bool = False
    capacidad: int = 2
    cerrada: bool = False
    reservas_grupo: dict = field(default_factory=dict)
    activos_grupo: dict = field(default_factory=dict)


def avatar_discord(datos, discord_id):
    avatar = datos.get("avatar")
    if isinstance(avatar, str) and re.fullmatch(r"(?:a_)?[a-f0-9]{32}", avatar):
        return f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar}.png?size=64"
    discriminador = datos.get("discriminator", "0")
    if isinstance(discriminador, str) and discriminador.isascii() and discriminador.isdecimal() and discriminador != "0":
        indice = int(discriminador) % 5
    else:
        indice = (int(discord_id) >> 22) % 6
    return f"https://cdn.discordapp.com/embed/avatars/{indice}.png"


class Perfiles:
    def __init__(self, ruta, client_id, secreto, url_publica):
        self.ruta = ruta
        self.client_id = client_id
        self.secreto = secreto
        self.discord_configurado = bool(client_id and secreto)
        self.retorno = url_publica + RETORNO
        self.solicitudes = {}
        self.retornos = {}
        self.sesiones = {}
        self.salas = {}
        self.lock = Lock()
        with closing(sqlite3.connect(self.ruta)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS perfiles (
                       discord_id TEXT PRIMARY KEY, steam_id INTEGER NOT NULL UNIQUE)""")

            db.execute("""CREATE TABLE IF NOT EXISTS sesiones (
                       huella BLOB PRIMARY KEY, vence REAL NOT NULL, perfil TEXT NOT NULL)""")
            instante = time.time()
            db.execute("DELETE FROM sesiones WHERE vence <= ?", (instante,))
            for huella, vence, perfil in db.execute("SELECT huella, vence, perfil FROM sesiones"):
                self.sesiones[huella] = (time.monotonic() + (vence - instante),
                                         PerfilDiscord(**json.loads(perfil)))

    def sesion_guardada(self, token):
        return self.sesiones.get(hashlib.sha256(token.encode()).digest(), (0, None))

    def steam_id(self, discord_id):
        with closing(sqlite3.connect(self.ruta)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            resultado = db.execute("SELECT steam_id FROM perfiles WHERE discord_id = ?",
                                   (discord_id,)).fetchone()
            if resultado:
                return str(resultado[0])
            while True:
                candidato = BASE_STEAMID + 1 + secrets.randbelow(MAX_CUENTA_STEAM)
                insertado = db.execute("INSERT INTO perfiles VALUES (?, ?) "
                                       "ON CONFLICT(steam_id) DO NOTHING", (discord_id, candidato))
                if insertado.rowcount:
                    return str(candidato)

    def iniciar(self):
        if not self.discord_configurado:
            raise ErrorAPI(HTTPStatus.SERVICE_UNAVAILABLE,
                           "Falta activar la aplicación de Discord en Jellymangel.")
        ahora = time.monotonic()
        with self.lock:
            for token, solicitud in list(self.solicitudes.items()):
                if solicitud.expira <= ahora:
                    self.solicitudes.pop(token)
                    self.retornos.pop(solicitud.estado, None)
            if len(self.solicitudes) >= 128:
                raise ErrorAPI(HTTPStatus.TOO_MANY_REQUESTS, "Hay demasiadas vinculaciones pendientes.")
            token, estado = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self.solicitudes[token] = Vinculacion(ahora + VIGENCIA, estado)
            self.retornos[estado] = token
        parametros = urlencode({"client_id": self.client_id, "scope": "identify",
                                "response_type": "code", "redirect_uri": self.retorno,
                                "state": estado})
        return {"url": f"{INICIO_DISCORD}?{parametros}", "token": token}

    def consultar(self, token):
        with self.lock:
            solicitud = self.solicitudes.get(token)
            if solicitud is None or solicitud.expira <= time.monotonic():
                raise ErrorAPI(HTTPStatus.GONE, "La vinculación expiró. Vuelve a intentarlo.")
            if solicitud.error:
                self.solicitudes.pop(token)
                raise ErrorAPI(HTTPStatus.BAD_REQUEST, solicitud.error)
            if solicitud.perfil:
                self.solicitudes.pop(token)
                ahora = time.monotonic()
                self.sesiones = {k: v for k, v in self.sesiones.items() if v[0] > ahora}
                if len(self.sesiones) >= 512:
                    raise ErrorAPI(HTTPStatus.TOO_MANY_REQUESTS, "Hay demasiadas sesiones activas.")
                sesion = secrets.token_urlsafe(32)
                huella = hashlib.sha256(sesion.encode()).digest()
                with closing(sqlite3.connect(self.ruta)) as db, db:
                    instante = time.time()
                    db.execute("DELETE FROM sesiones WHERE vence <= ?", (instante,))
                    db.execute("INSERT INTO sesiones VALUES (?, ?, ?)",
                               (huella, instante + VIGENCIA_SESION, json.dumps(asdict(solicitud.perfil))))
                self.sesiones[huella] = (ahora + VIGENCIA_SESION, solicitud.perfil)
                return {"estado": "listo", "perfil": asdict(solicitud.perfil), "sesion": sesion}
            return {"estado": "pendiente"}

    def perfil_sesion(self, token, ahora):
        sesion = self.sesion_guardada(token)
        if not sesion or sesion[0] <= ahora:
            raise ErrorAPI(HTTPStatus.UNAUTHORIZED, "Tu sesión expiró. Vuelve a vincular Discord.")
        return sesion[1]

    def recuperar_sesion(self, token):
        with self.lock:
            return {"perfil": asdict(self.perfil_sesion(token, time.monotonic()))}

    def directorio(self, token, accion, datos):
        ahora = time.monotonic()
        with self.lock:
            perfil = self.perfil_sesion(token, ahora)
            for dueno, sala in list(self.salas.items()):
                if sala.expira <= ahora:
                    self.cerrar_sala(dueno, ahora)
            if accion == "listar":
                return {"salas": [{"id": sala.id, "anfitrion": sala.anfitrion,
                                   "jugadores": sala.jugadores, "capacidad": sala.capacidad,
                                   "cerrada": sala.cerrada,
                                   "preparando": sala.preparando, "soy_anfitrion": dueno == token}
                                  for dueno, sala in self.salas.items()]}
            if accion == "publicar":
                codigo, jugadores = datos.get("codigo"), datos.get("jugadores")
                if not isinstance(codigo, str) or not CODIGO_SALA.fullmatch(codigo):
                    raise ErrorAPI(HTTPStatus.BAD_REQUEST, "Código u ocupación inválidos.")
                capacidad = int(codigo[0]) if "-" in codigo else 2
                if type(jugadores) is not int or not 1 <= jugadores <= capacidad:
                    raise ErrorAPI(HTTPStatus.BAD_REQUEST, "Código u ocupación inválidos.")
                sala = self.salas.get(token)
                if sala is not None and sala.preparando:
                    sala.codigo = codigo
                    sala.preparando = False
                elif sala is None or sala.codigo != codigo:
                    if sala is None and len(self.salas) >= 128:
                        raise ErrorAPI(HTTPStatus.TOO_MANY_REQUESTS, "El listado de salas está lleno.")
                    sala = SalaPublica(secrets.token_urlsafe(12), codigo, ahora + VIGENCIA_SALA,
                                       perfil.nombre, jugadores)
                    self.salas[token] = sala
                sala.capacidad = capacidad
                sala.jugadores = 2 if capacidad == 2 and sala.invitado_hasta > ahora else jugadores
                if capacidad > 2:
                    sala.cerrada = jugadores >= capacidad
                sala.expira = ahora + VIGENCIA_SALA
                return {"id": sala.id}
            if accion == "cerrar":
                self.cerrar_sala(token, ahora)
                return {}
            for dueno, sala in self.salas.items():
                if sala.id != datos.get("id"):
                    continue
                if sala.capacidad > 2:
                    return self.accion_grupo(accion, dueno, token, sala, ahora)
                if accion == "confirmar":
                    if not sala.preparando and (sala.reserva == token or sala.invitado == token):
                        sala.invitado = token
                        sala.invitado_hasta = ahora + VIGENCIA_INVITADO
                        sala.jugadores = 2
                    return {}
                if accion == "retirar":
                    if dueno == token and sala.preparando:
                        self.salas.pop(dueno)
                        return {}
                    if sala.invitado == token:
                        sala.invitado = ""
                        sala.invitado_hasta = 0
                    if sala.reserva == token:
                        sala.reserva = ""
                        sala.vence_reserva = 0
                    return {}
                if (dueno == token or sala.jugadores >= 2 or
                        sala.preparando or
                        (sala.vence_reserva > ahora and sala.reserva != token)):
                    raise ErrorAPI(HTTPStatus.CONFLICT, "La sala no tiene un puesto disponible.")
                sala.reserva = token
                sala.vence_reserva = ahora + VIGENCIA_RESERVA
                return {"codigo": sala.codigo}
            raise ErrorAPI(HTTPStatus.NOT_FOUND, "Esa sala ya no está disponible.")

    def accion_grupo(self, accion, dueno, token, sala, ahora):
        sala.reservas_grupo = {k: v for k, v in sala.reservas_grupo.items() if v > ahora}
        sala.activos_grupo = {k: v for k, v in sala.activos_grupo.items() if v > ahora}
        if accion == "confirmar":
            if token == dueno:
                sala.expira = ahora + VIGENCIA_SALA
                sala.jugadores = 1 + len(sala.activos_grupo)
                sala.cerrada = sala.jugadores >= sala.capacidad
            elif token in sala.reservas_grupo or token in sala.activos_grupo:
                sala.reservas_grupo.pop(token, None)
                sala.activos_grupo[token] = ahora + VIGENCIA_INVITADO
            return {}
        if accion == "retirar":
            if token == dueno:
                self.cerrar_sala(dueno, ahora)
            else:
                sala.reservas_grupo.pop(token, None)
                sala.activos_grupo.pop(token, None)
            return {}
        if (token == dueno or sala.cerrada or sala.jugadores >= sala.capacidad or
                (token not in sala.reservas_grupo and len(sala.reservas_grupo.keys() | sala.activos_grupo.keys()) >= sala.capacidad - 1)):
            raise ErrorAPI(HTTPStatus.CONFLICT, "La sala no tiene un puesto disponible.")
        sala.reservas_grupo[token] = ahora + VIGENCIA_RESERVA_GRUPO
        return {"codigo": sala.codigo}

    def cerrar_sala(self, dueno, ahora):
        sala = self.salas.pop(dueno, None)
        if sala is not None and sala.capacidad > 2:
            candidatos = [token for token, expira in sala.activos_grupo.items()
                          if expira > ahora and token not in self.salas
                          and self.sesion_guardada(token)[0] > ahora]
            if candidatos:
                elegido = candidatos[0]
                sala.activos_grupo.pop(elegido, None)
                sala.anfitrion = self.sesion_guardada(elegido)[1].nombre
                sala.jugadores = len(candidatos)
                sala.expira = ahora + VIGENCIA_SALA
                sala.cerrada = False
                self.salas[elegido] = sala
            return
        if sala is None or sala.jugadores != 2 or sala.invitado_hasta <= ahora:
            return
        sesion = self.sesion_guardada(sala.invitado)
        if sesion and sesion[0] > ahora and sala.invitado not in self.salas:
            nuevo = sesion[1].nombre
            self.salas[sala.invitado] = SalaPublica(sala.id, "", ahora + VIGENCIA_TRASPASO,
                                                   nuevo, 1, preparando=True)

    def completar(self, estado, codigo):
        with self.lock:
            token = self.retornos.pop(estado, None)
            solicitud = self.solicitudes.get(token)
            if solicitud is None or solicitud.expira <= time.monotonic():
                raise ErrorAPI(HTTPStatus.GONE, "La vinculación expiró o ya se usó.")
        if not codigo:
            mensaje = "La autorización de Discord se canceló."
            with self.lock:
                solicitud.error = mensaje
            raise ErrorAPI(HTTPStatus.BAD_REQUEST, mensaje)
        try:
            datos = self.perfil_discord(codigo)
            discord_id = datos["id"]
            if not isinstance(discord_id, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", discord_id):
                raise ValueError("Discord devolvió un ID inválido.")
            nombre = nombre_para_juego(datos.get("global_name") or datos["username"])
            perfil = PerfilDiscord(discord_id, nombre, self.steam_id(discord_id),
                                   avatar_discord(datos, discord_id))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            detalle = f"HTTP {error.code}" if isinstance(error, HTTPError) else type(error).__name__
            print(f"Error verificando el perfil de Discord: {detalle}", file=sys.stderr, flush=True)
            with self.lock:
                solicitud.error = "Jellymangel no pudo verificar tu perfil de Discord."
            raise ErrorAPI(HTTPStatus.BAD_GATEWAY, solicitud.error) from error
        with self.lock:
            solicitud.perfil = perfil

    def perfil_discord(self, codigo):
        formulario = urlencode({"grant_type": "authorization_code", "code": codigo,
                                "redirect_uri": self.retorno, "client_id": self.client_id,
                                "client_secret": self.secreto}).encode()
        canje = Request(API_DISCORD + "/oauth2/token", data=formulario,
                        headers={"Content-Type": "application/x-www-form-urlencoded",
                                 "User-Agent": AGENTE_DISCORD})
        with abrir_https(canje, timeout=8) as respuesta:
            token = json.load(respuesta)["access_token"]
        consulta = Request(API_DISCORD + "/users/@me",
                           headers={"Authorization": f"Bearer {token}",
                                    "User-Agent": AGENTE_DISCORD})
        with abrir_https(consulta, timeout=8) as respuesta:
            return json.load(respuesta)


class Servidor(ThreadingHTTPServer):
    def get_request(self):
        sock, direccion = super().get_request()
        sock.settimeout(10)
        return sock, direccion


class Peticion(BaseHTTPRequestHandler):
    def token(self):
        esquema, _, token = self.headers.get("Authorization", "").partition(" ")
        if esquema.lower() != "bearer" or not TOKEN.fullmatch(token):
            raise ErrorAPI(HTTPStatus.UNAUTHORIZED, "Falta el token de sesión.")
        return token

    def datos_json(self):
        try:
            tam = int(self.headers.get("Content-Length", "0"))
            if not 0 < tam <= 8192:
                raise ValueError
            datos = json.loads(self.rfile.read(tam))
            if not isinstance(datos, dict):
                raise ValueError
            return datos
        except (ValueError, OSError) as error:
            raise ErrorAPI(HTTPStatus.BAD_REQUEST, "Petición JSON inválida.") from error

    def log_message(self, formato, *args):
        # La URL de retorno contiene un código OAuth de un solo uso.
        return

    def responder(self, codigo, datos, tipo="application/json"):
        if tipo == "application/json":
            datos = json.dumps(datos, ensure_ascii=False)
        datos = datos.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", f"{tipo}; charset=utf-8")
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(datos)

    def do_POST(self):
        try:
            if self.path == "/v1/discord/iniciar":
                datos = self.server.perfiles.iniciar()
            elif self.path == "/v1/discord/estado":
                datos = self.server.perfiles.consultar(self.token())
            elif self.path == "/v1/discord/sesion":
                datos = self.server.perfiles.recuperar_sesion(self.token())
            elif self.path in ("/v1/salas/listar", "/v1/salas/publicar",
                               "/v1/salas/unirse", "/v1/salas/cerrar",
                               "/v1/salas/confirmar", "/v1/salas/retirar"):
                datos = self.server.perfiles.directorio(
                    self.token(), self.path.rsplit("/", 1)[-1], self.datos_json())
            else:
                raise ErrorAPI(HTTPStatus.NOT_FOUND, "Ruta no encontrada.")
        except ErrorAPI as error:
            self.responder(error.codigo, {"error": str(error)})
        else:
            self.responder(HTTPStatus.OK, datos)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/v1/partida-base":
            try:
                datos = (Path(__file__).resolve().parent / "recursos" / "SSSS-SAVEDATA0").read_bytes()
            except OSError:
                self.responder(HTTPStatus.NOT_FOUND, "Partida base no disponible.", "text/plain")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)
            return
        if url.path == "/salud":
            self.responder(HTTPStatus.OK, {"estado": "ok",
                                          "discord_configurado": self.server.perfiles.discord_configurado})
            return
        if url.path != RETORNO:
            self.responder(HTTPStatus.NOT_FOUND, "Ruta no encontrada.", "text/plain")
            return
        parametros = parse_qs(url.query)
        try:
            self.server.perfiles.completar(parametros.get("state", [""])[0],
                                          parametros.get("code", [""])[0])
        except ErrorAPI as error:
            self.responder(error.codigo, pagina_discord("No se pudo vincular Discord", str(error)),
                           "text/html")
        else:
            self.responder(HTTPStatus.OK, pagina_discord(
                "Discord vinculado", "Ya puedes cerrar esta pestaña y volver a SSSS Online."),
                "text/html")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--puerto", type=int, default=8765)
    parser.add_argument("--base-datos", default="perfiles-discord.sqlite3")
    args = parser.parse_args()
    try:
        url = validar_url_api(os.environ["SSSS_API_URL"])
        client_id = os.environ.get("DISCORD_CLIENT_ID")
        secreto = os.environ.get("DISCORD_CLIENT_SECRET")
        perfiles = Perfiles(args.base_datos, client_id, secreto, url)
        with Servidor(("127.0.0.1", args.puerto), Peticion) as servidor:
            servidor.perfiles = perfiles
            print(f"API local en el puerto {args.puerto}. Retorno de Discord: {perfiles.retorno}",
                  flush=True)
            servidor.serve_forever()
    except KeyError as error:
        parser.error(f"Falta la variable de entorno {error.args[0]}.")
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
