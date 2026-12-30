"""Sincronización de voces de Jellymangel, exclusivamente fuera de la pelea."""
import base64
import hashlib
import json
import os
import re
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request

from discord_cliente import archivo_sesion, TOKEN_SESION
from perfil_discord import abrir_https, url_api_configurada


def conexion():
    api = url_api_configurada()
    try:
        sesion = json.loads(archivo_sesion().read_text(encoding="utf-8"))
        if api and sesion["api"] == api and TOKEN_SESION.fullmatch(sesion["token"]):
            return api, sesion["token"]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    raise ValueError("Vincula Discord para sincronizar las voces.")


def consultar(accion, **datos):
    api, token = conexion()
    req = Request(api+"/v1/voces/"+accion,
                  headers={"Authorization": "Bearer "+token, "Content-Type": "application/json"},
                  data=json.dumps(datos).encode())
    try:
        with abrir_https(req, timeout=6) as respuesta:
            return json.loads(respuesta.read(1300000))
    except HTTPError as exc:
        with exc:
            try:
                mensaje = json.loads(exc.read(4096))["error"]
            except (KeyError, ValueError, TypeError):
                mensaje = f"Jellymangel respondió con HTTP {exc.code}."
        raise ValueError(mensaje) from exc


def enviar(clave, frase, pcm):
    return consultar("guardar", clave=clave, frase=frase,
                     audio=base64.b64encode(pcm).decode("ascii"))


def escribir(ruta, datos):
    with tempfile.NamedTemporaryFile(dir=ruta.parent, delete=False) as archivo:
        archivo.write(datos)
    os.replace(archivo.name, ruta)


def carpeta_local():
    api, token = conexion()
    carpeta = archivo_sesion().parent / "voces" / hashlib.sha256((api+token).encode()).hexdigest()
    carpeta.mkdir(mode=0o700, parents=True, exist_ok=True)
    return carpeta


def seleccion(carpeta):
    try:
        return set(json.loads((carpeta / "seleccion.json").read_bytes()))
    except (OSError, ValueError):
        return set()


def listar():
    registros = []
    argumentos = {}
    while True:
        pagina = consultar("lista", **argumentos)
        registros.extend(pagina["registros"])
        if not pagina.get("antes"):
            return registros
        argumentos = {"antes": pagina["antes"]}


def descargar(reg):
    if not re.fullmatch("[a-f0-9]{64}", reg["id"]):
        raise ValueError("Identificador incorrecto")
    audio = base64.b64decode(consultar("audio", id=reg["id"])["audio"], validate=True)
    huella = hashlib.sha256((reg["clave"]+"\0"+reg["frase"]).encode()+audio).hexdigest()
    if huella != reg["id"] or not 1000 <= len(audio) <= 960000:
        raise ValueError("Voz incompleta")
    return audio


def actualizar(carpeta, registros, elegidas, detener, informar):
    inicio = time.monotonic()
    if len(elegidas)>64:
        raise ValueError("Elige hasta 64 voces por equipo.")
    for reg in registros:
        if detener.is_set():
            return
        if not re.fullmatch("[a-f0-9]{64}", reg["id"]):
            raise ValueError("Registro inválido.")
        destino = carpeta / reg["id"]
        if reg["id"] in elegidas and not destino.exists():
            if time.monotonic()-inicio > 45:
                raise TimeoutError("Tiempo agotado. Vuelve a guardar la selección.")
            informar("Descargando voces seleccionadas…")
            escribir(destino, descargar(reg))
    vigentes = {r["id"] for r in registros} & elegidas
    escribir(carpeta/"lista.json", json.dumps(registros).encode())
    escribir(carpeta/"seleccion.json", json.dumps(sorted(vigentes)).encode())
    for fichero in carpeta.iterdir():
        if re.fullmatch("[a-f0-9]{64}", fichero.name) and fichero.name not in vigentes:
            fichero.unlink(missing_ok=True)


def sincronizar(detener, informar):
    try:
        carpeta = carpeta_local()
    except ValueError:
        return []
    try:
        informar("Consultando catálogo de Jellymangel…")
        actualizar(carpeta, listar(), seleccion(carpeta), detener, informar)
    except (OSError, ValueError, KeyError, TypeError):
        informar("Sin conexión. Usando voces descargadas.")
    try:
        registros = json.loads((carpeta/"lista.json").read_bytes())
    except (OSError, ValueError):
        return []
    elegidas = seleccion(carpeta)
    return [(r["clave"], r["frase"], (carpeta/r["id"]).read_bytes())
            for r in registros if r["id"] in elegidas and re.fullmatch("[a-f0-9]{64}", r["id"])
            and (carpeta/r["id"]).is_file()]
