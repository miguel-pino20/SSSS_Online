"""Actualizaciones de los binarios publicados en GitHub Releases."""

import hashlib
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import shutil
import subprocess
import ssl
import sys
import tempfile
from threading import Thread
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

VERSION = "V0.0.10B"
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
    if sys.platform.startswith("linux"):
        original = entorno.pop("LD_LIBRARY_PATH_ORIG", None)
        entorno.pop("LD_LIBRARY_PATH", None)
        if original is not None:
            entorno["LD_LIBRARY_PATH"] = original
    subprocess.Popen([str(programa), *map(str, args)], env=entorno)


def obtener_release(nombre):
    try:
        with abrir(RELEASES) as respuesta:
            return json.load(respuesta)
    except HTTPError as error:
        if error.code not in (403, 429):
            raise
        error.close()

    base = f"https://github.com/{REPO}/releases"
    with abrir(base + "/latest") as respuesta:
        etiqueta = respuesta.geturl().removeprefix(base + "/tag/")
    version(etiqueta)
    if version(etiqueta) <= version(VERSION):
        return {"tag_name": etiqueta, "assets": []}
    with abrir(base + "/expanded_assets/" + etiqueta) as respuesta:
        html = respuesta.read(1024 * 1024).decode("utf-8")
    huella = re.search(r'aria-label="Copy to clipboard digest for ' + re.escape(nombre)
                       + r'"[^>]*?\bvalue="(sha256:[0-9a-f]{64})"', html)
    if not huella:
        raise ValueError("GitHub no devolvió el SHA-256 del archivo.")
    return {"tag_name": etiqueta, "assets": [{
        "name": nombre, "digest": huella[1],
        "browser_download_url": f"{base}/download/{etiqueta}/{nombre}",
    }]}


def actualizar(informar=lambda _: None, progreso=lambda _: None):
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
        release = obtener_release(nombre)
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
        informar(f"Descargando {tag}…")
        suma = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=destino.parent, suffix=destino.suffix,
                                         prefix=".ssss-update-", delete=False) as archivo:
            temporal = Path(archivo.name)
            with abrir(url) as respuesta:
                total = int(respuesta.headers.get("Content-Length") or 0)
                descargado = 0
                while bloque := respuesta.read(1024 * 1024):
                    suma.update(bloque)
                    archivo.write(bloque)
                    descargado += len(bloque)
                    if total:
                        progreso(min(100, descargado * 100 / total))
        if "sha256:" + suma.hexdigest() != huella:
            informar("La actualización no se pudo verificar")
            return False
        informar(f"Instalando {tag}…")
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
            from interfaz_descubrir import main
            main("Cierra las otras ventanas para actualizar")
            return
        lanzar(destino, "--limpiar-actualizacion", origen)
    finally:
        copia.unlink(missing_ok=True)


def comprobar_con_ventana():
    import tkinter as tk
    from tkinter import ttk

    from tema_ssss import aplicar_tema

    raiz = tk.Tk()
    aplicar_tema(raiz)
    raiz.title("Actualizar SSSS Online")
    raiz.resizable(False, False)
    panel = ttk.Frame(raiz, padding=24)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="SSSS Online", style="Titulo.TLabel").pack(anchor="w")
    estado = tk.StringVar(value="Buscando actualizaciones…")
    ttk.Label(panel, textvariable=estado).pack(anchor="w", pady=(10, 6))
    barra = ttk.Progressbar(panel, mode="indeterminate", length=340)
    barra.pack(fill="x")
    barra.start(12)
    ttk.Label(panel, text=f"Versión instalada {VERSION}").pack(anchor="w", pady=(8, 0))
    raiz.protocol("WM_DELETE_WINDOW", lambda: None)
    eventos = SimpleQueue()
    resultado = False
    mensaje = ""

    def trabajar():
        try:
            instalado = actualizar(lambda texto: eventos.put(("estado", texto)),
                                    lambda porcentaje: eventos.put(("progreso", porcentaje)))
        except Exception:
            eventos.put(("estado", "No se pudo comprobar o instalar la actualización"))
            instalado = False
        eventos.put(("fin", instalado))

    def leer():
        nonlocal resultado, mensaje
        try:
            while True:
                tipo, valor = eventos.get_nowait()
                if tipo == "fin":
                    resultado = valor
                    mensaje = estado.get()
                    raiz.destroy()
                    return
                if tipo == "estado":
                    estado.set(valor)
                elif tipo == "progreso":
                    if barra["mode"] == "indeterminate":
                        barra.stop()
                        barra.configure(mode="determinate")
                    barra["value"] = valor
        except Empty:
            raiz.after(60, leer)

    Thread(target=trabajar, daemon=True).start()
    raiz.after(60, leer)
    raiz.mainloop()
    return resultado, mensaje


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
    instalado, estado = False, ""
    if getattr(sys, "frozen", False) or os.environ.get("APPIMAGE"):
        import tkinter as tk

        try:
            instalado, estado = comprobar_con_ventana()
        except tk.TclError:
            estados = []
            instalado = actualizar(estados.append)
            estado = estados[-1] if estados else ""
    if not instalado:
        from interfaz_descubrir import main
        main(estado)


if __name__ == "__main__":
    iniciar()
