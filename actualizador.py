"""Actualizaciones de los binarios publicados en GitHub Releases."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import ssl
import sys
import tempfile
import time
from urllib.request import Request, urlopen

VERSION = "V0.0.4B"
REPO = "miguel-pino20/SSSS_Online"
RELEASES = f"https://api.github.com/repos/{REPO}/releases/latest"
VERSION_VALIDA = re.compile(r"V(\d+)\.(\d+)\.(\d+)([A-Z]?)")


def version(tag):
    coincidencia = VERSION_VALIDA.fullmatch(tag)
    if not coincidencia:
        raise ValueError("Versión inválida")
    mayor, menor, parche, sufijo = coincidencia.groups()
    return int(mayor), int(menor), int(parche), sufijo or "["


def contexto_https():
    if getattr(sys, "frozen", False):
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


def abrir(url):
    return urlopen(Request(url, headers={"User-Agent": "SSSS-Online"}), timeout=7,
                   context=contexto_https())


def lanzar(programa, *args):
    entorno = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([str(programa), *map(str, args)], env=entorno)


def actualizar(informar=lambda _: None):
    if os.name == "nt" and getattr(sys, "frozen", False):
        destino = Path(sys.executable)
        nombre = "SSSS-Online-Windows-x86_64.exe"
    elif os.environ.get("APPIMAGE"):
        destino = Path(os.environ["APPIMAGE"])
        nombre = "SSSS-Online-Linux-x86_64.AppImage"
    else:
        return False

    temporal = None
    try:
        with abrir(RELEASES) as respuesta:
            release = json.load(respuesta)
        tag = release["tag_name"]
        if version(tag) <= version(VERSION):
            informar("Versión al día")
            return False
        activo = next(a for a in release["assets"] if a["name"] == nombre)
        url = f"https://github.com/{REPO}/releases/download/{tag}/{nombre}"
        huella = activo["digest"]
        if activo["browser_download_url"] != url or not re.fullmatch(r"sha256:[0-9a-f]{64}", huella):
            informar("La actualización no se pudo verificar")
            return False
        suma = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=destino.parent, suffix=destino.suffix,
                                         prefix=".ssss-update-", delete=False) as archivo:
            temporal = Path(archivo.name)
            with abrir(url) as respuesta:
                while bloque := respuesta.read(1024 * 1024):
                    suma.update(bloque)
                    archivo.write(bloque)
        if "sha256:" + suma.hexdigest() != huella:
            informar("La actualización no se pudo verificar")
            return False
        if os.name == "nt":
            lanzar(temporal, "--aplicar-actualizacion", destino)
            temporal = None
        else:
            temporal.chmod(destino.stat().st_mode & 0o777)
            temporal.replace(destino)
            lanzar(destino)
        return True
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        informar("No se pudo comprobar o instalar la actualización")
        return False
    finally:
        if temporal:
            temporal.unlink(missing_ok=True)


def aplicar_windows(destino):
    origen = Path(sys.executable)
    if (origen.parent != destino.parent or not origen.name.startswith(".ssss-update-")
            or destino.suffix.lower() != ".exe" or destino == origen):
        return
    with tempfile.NamedTemporaryFile(dir=destino.parent, delete=False) as archivo:
        copia = Path(archivo.name)
    try:
        shutil.copyfile(origen, copia)
        for _ in range(120):
            try:
                copia.replace(destino)
                break
            except PermissionError:
                time.sleep(0.25)
        else:
            lanzar(origen)
            return
        lanzar(destino, "--limpiar-actualizacion", origen)
    finally:
        copia.unlink(missing_ok=True)


def iniciar():
    argumentos = sys.argv[1:]
    if os.name == "nt" and getattr(sys, "frozen", False) and len(argumentos) == 2:
        opcion, ruta = argumentos
        archivo = Path(ruta)
        if opcion == "--aplicar-actualizacion":
            aplicar_windows(archivo)
            return
        if opcion == "--limpiar-actualizacion":
            if archivo.parent == Path(sys.executable).parent and archivo.name.startswith(".ssss-update-"):
                for _ in range(20):
                    try:
                        archivo.unlink(missing_ok=True)
                        break
                    except OSError:
                        time.sleep(0.25)
    estado = []
    if not actualizar(estado.append):
        from interfaz_descubrir import main
        main(estado[0] if estado else "")


if __name__ == "__main__":
    iniciar()
