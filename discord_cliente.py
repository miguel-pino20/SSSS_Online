"""Abre OAuth en el navegador y espera el perfil autorizado por Jellymangel."""

import json
import os
from pathlib import Path
from queue import Empty
import re
import subprocess
import sys
import tempfile
import time
import webbrowser
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request

from perfil_discord import PerfilDiscord, abrir_https

TOKEN_SESION = re.compile(r"[A-Za-z0-9_-]{43}")


class ErrorHTTP(OSError):
    def __init__(self, mensaje, codigo):
        super().__init__(mensaje)
        self.codigo = codigo


def archivo_sesion():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    return base / "ssss-online" / "sesion.json"


def guardar_sesion(api, token):
    if not isinstance(token, str) or not TOKEN_SESION.fullmatch(token):
        raise ValueError("Jellymangel devolvió un token de sesión inválido.")
    archivo = archivo_sesion()
    archivo.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=archivo.parent,
                                     delete=False) as temporal:
        ruta = Path(temporal.name)
        try:
            json.dump({"api": api, "token": token}, temporal)
            temporal.close()
            ruta.replace(archivo)
        finally:
            ruta.unlink(missing_ok=True)


def recuperar_sesion(api):
    archivo = archivo_sesion()
    try:
        guardada = json.loads(archivo.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    if not isinstance(guardada, dict) or guardada.get("api") != api:
        return None
    token = guardada.get("token")
    if not isinstance(token, str) or not TOKEN_SESION.fullmatch(token):
        return None
    try:
        datos = llamar_api(api, "/v1/discord/sesion", token)
    except ErrorHTTP as error:
        if error.codigo == 401:
            # Evita borrar una sesión nueva guardada por otra ventana.
            try:
                if json.loads(archivo.read_text(encoding="utf-8")) == guardada:
                    archivo.unlink(missing_ok=True)
            except (FileNotFoundError, ValueError):
                pass
            return None
        raise
    return PerfilDiscord.desde_json(datos["perfil"]), token


def llamar_api(api, ruta, token=None, datos=None):
    cabeceras = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    peticion = Request(api + ruta, data=json.dumps(datos or {}).encode(), headers=cabeceras)
    try:
        with abrir_https(peticion, timeout=8) as respuesta:
            return json.loads(respuesta.read(16384))
    except HTTPError as error:
        try:
            mensaje = json.loads(error.read(4096))["error"]
        except (ValueError, KeyError, TypeError):
            mensaje = f"Jellymangel respondió con HTTP {error.code}."
        finally:
            error.close()
        raise ErrorHTTP(mensaje, error.code) from error
    except (URLError, TimeoutError) as error:
        raise OSError("No se pudo conectar con la API de Jellymangel.") from error


def abrir_navegador(url):
    if not (sys.platform.startswith("linux") and getattr(sys, "frozen", False)):
        return webbrowser.open(url)

    entorno = os.environ.copy()
    original = entorno.get("LD_LIBRARY_PATH_ORIG")
    if original is None:
        entorno.pop("LD_LIBRARY_PATH", None)
    else:
        entorno["LD_LIBRARY_PATH"] = original
    try:
        resultado = subprocess.run(
            ["xdg-open", url], env=entorno, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return resultado.returncode == 0


def vincular_discord(api, cancelacion, informar, mostrar_enlace):
    inicio = llamar_api(api, "/v1/discord/iniciar")
    enlace = urlsplit(inicio["url"])
    if (enlace.scheme, enlace.netloc, enlace.path) != ("https", "discord.com", "/oauth2/authorize"):
        raise ValueError("Jellymangel devolvió un enlace de Discord inválido.")
    if cancelacion.is_set():
        return None
    mostrar_enlace(inicio["url"])
    if abrir_navegador(inicio["url"]):
        informar("Autoriza el acceso en Discord. Si el navegador no aparece, copia el enlace.")
    else:
        informar("Copia el enlace y ábrelo en tu navegador para autorizar Discord.")
    limite = time.monotonic() + 300
    while time.monotonic() < limite and not cancelacion.wait(2):
        respuesta = llamar_api(api, "/v1/discord/estado", inicio["token"])
        if respuesta["estado"] == "listo":
            return PerfilDiscord.desde_json(respuesta["perfil"]), respuesta["sesion"]
    if not cancelacion.is_set():
        raise OSError("Expiró la autorización de Discord. Vuelve a intentarlo.")
    return None


def descargar_avatar(perfil):
    if not perfil.avatar:
        return None
    try:
        peticion = Request(perfil.avatar, headers={
            "User-Agent": "SSSS Online (https://jellymangel.ddns.net/ssss, 1.0)",
            "Accept": "image/png",
        })
        with abrir_https(peticion, timeout=4) as respuesta:
            datos = respuesta.read(262145)
    except (OSError, ValueError):
        return None
    if len(datos) <= 262144 and datos.startswith(b"\x89PNG\r\n\x1a\n"):
        return datos
    return None


def mantener_directorio(api, token, comandos, informar):
    proxima_consulta = 0
    anuncio = None
    publicar = False
    sala_invitado = None
    pausado = False

    def llamar(accion, datos=None):
        return llamar_api(api, "/v1/salas/" + accion, token, datos)

    while True:
        try:
            espera = None if pausado else max(0, proxima_consulta - time.monotonic())
            accion, datos = comandos.get(timeout=espera)
        except Empty:
            accion, datos = "listar", None
        try:
            if accion == "salir":
                try:
                    if publicar:
                        llamar("cerrar")
                    if sala_invitado:
                        llamar("retirar", {"id": sala_invitado})
                finally:
                    informar("directorio_cerrado", None)
                return
            if accion == "pausar":
                pausado = True
            elif accion == "continuar":
                pausado = False
                proxima_consulta = 0
            elif accion == "publicar":
                anuncio = datos
                publicar = True
                proxima_consulta = 0
            elif accion == "cerrar":
                anuncio = None
                if publicar:
                    publicar = False
                    llamar("cerrar")
                proxima_consulta = 0
            elif accion == "unirse":
                informar("sala_elegida", (datos, llamar("unirse", {"id": datos})["codigo"]))
            elif accion == "confirmar":
                sala_invitado = datos
                proxima_consulta = 0
            elif accion == "retirar":
                sala_invitado = None
                llamar("retirar", {"id": datos})
            elif accion == "listar":
                if anuncio:
                    llamar("publicar", anuncio)
                salas = llamar("listar")["salas"]
                if sala_invitado and any(sala["id"] == sala_invitado
                                         and (not sala.get("soy_anfitrion") or sala["capacidad"] > 2)
                                         for sala in salas):
                    llamar("confirmar", {"id": sala_invitado})
                informar("salas", salas)
        except (OSError, ValueError, KeyError, TypeError) as error:
            if accion == "salir":
                return
            informar("sala_error" if accion == "unirse" else "salas_error", str(error))
        finally:
            if accion == "listar":
                proxima_consulta = time.monotonic() + 5
