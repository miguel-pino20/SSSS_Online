"""Selección del entorno y detección de la ventana de SSSS."""

from contextlib import suppress
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

LINUX = sys.platform.startswith("linux")


def ejecutable_valido(ruta):
    return ruta.is_file() and os.access(ruta, os.X_OK)


def instalaciones_linux():
    datos = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    steam = (datos / "Steam", Path.home() / ".steam/root",
             Path.home() / ".var/app/com.valvesoftware.Steam/data/Steam")
    lutris = (datos / "lutris/runners/wine",
              Path.home() / ".var/app/net.lutris.Lutris/data/lutris/runners/wine")
    bibliotecas = set(steam)
    for raiz in steam:
        try:
            bibliotecas.update(Path(ruta) for ruta in re.findall(
                r'"path"\s+"([^"]+)"', (raiz / "steamapps/libraryfolders.vdf").read_text()))
        except (OSError, UnicodeError):
            continue
    rutas = {}
    wine = shutil.which("wine")
    if wine:
        rutas[Path(wine).resolve()] = (str(Path(wine)), "Wine del sistema")
    for base in lutris:
        for archivo in sorted(base.glob("*/bin/wine")):
            if ejecutable_valido(archivo) and not (archivo.parents[1] / "proton").is_file():
                rutas.setdefault(archivo.resolve(), (str(archivo), archivo.parents[1].name))
    bases_proton = (*lutris, *(raiz / "compatibilitytools.d" for raiz in steam),
                    *(raiz / "steamapps/common" for raiz in sorted(bibliotecas)),
                    datos / "umu/compatibilitytools", Path("/usr/share/steam/compatibilitytools.d"))
    for base in bases_proton:
        for archivo in sorted(base.glob("*/proton")):
            if ejecutable_valido(archivo):
                rutas.setdefault(archivo.resolve(), (str(archivo), f"{archivo.parent.name} (Proton)"))
    opciones = {}
    for ruta, etiqueta in rutas.values():
        opciones[etiqueta if etiqueta not in opciones else f"{etiqueta} · {ruta}"] = ruta
    return opciones


def comando_juego(juego, lanzador):
    entorno = os.environ.copy()
    if getattr(sys, "frozen", False) and LINUX:
        original = entorno.pop("LD_LIBRARY_PATH_ORIG", None)
        entorno.pop("LD_LIBRARY_PATH", None)
        if original is not None:
            entorno["LD_LIBRARY_PATH"] = original
    if not LINUX:
        return (str(juego),), entorno
    herramienta = Path(lanzador)
    if not lanzador or not ejecutable_valido(herramienta):
        raise OSError("Selecciona un ejecutable de Wine o Proton disponible en Configuración.")
    prefijo = next((p.parent for p in juego.parents if p.name == "drive_c"
                   and (p.parent / "system.reg").is_file()), None)
    if herramienta.name != "proton":
        if prefijo is not None:
            entorno["WINEPREFIX"] = str(prefijo)
        return (lanzador, str(juego)), entorno

    datos = Path(entorno.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    bases_umu = (datos / "lutris/runtime",
                 Path.home() / ".var/app/net.lutris.Lutris/data/lutris/runtime",
                 Path("/usr/share"), Path("/usr/local/share"))
    umu = shutil.which("umu-run") or next(
        (str(base / "umu/umu-run") for base in bases_umu if ejecutable_valido(base / "umu/umu-run")),
        None,
    )
    if umu:
        entorno.update(PROTONPATH=str(herramienta.parent), GAMEID="umu-default",
                       PROTON_VERB="waitforexitandrun")
        if prefijo is not None:
            entorno["WINEPREFIX"] = str(prefijo)
        else:
            entorno.setdefault("WINEPREFIX", str(Path.home() / "Games/umu/ssss-online"))
        return (umu, str(juego)), entorno

    steam = next((p for p in (datos / "Steam", Path.home() / ".steam/root",
                               Path.home() / ".var/app/com.valvesoftware.Steam/data/Steam")
                  if p.is_dir()), None)
    if steam is None:
        raise OSError("Para abrir con Proton, instala umu-run o Steam.")
    compat = (prefijo.parent if prefijo is not None and prefijo.name == "pfx"
              else datos / "ssss-online/proton")
    compat.mkdir(parents=True, exist_ok=True)
    entorno.update(STEAM_COMPAT_DATA_PATH=str(compat), STEAM_COMPAT_CLIENT_INSTALL_PATH=str(steam),
                   STEAM_COMPAT_INSTALL_PATH=str(juego.parent), SteamAppId="0", SteamGameId="0")
    return (lanzador, "waitforexitandrun", str(juego)), entorno


def ventana_windows(pid, cerrar=False):
    import ctypes
    from ctypes import wintypes

    usuario = ctypes.WinDLL("user32")
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    usuario.EnumWindows.argtypes = (callback, wintypes.LPARAM)
    usuario.IsWindowVisible.argtypes = (wintypes.HWND,)
    usuario.IsIconic.argtypes = (wintypes.HWND,)
    usuario.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    usuario.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
    usuario.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    encontrada = False

    @callback
    def buscar(ventana, _):
        nonlocal encontrada
        if usuario.IsWindowVisible(ventana) and (cerrar or not usuario.IsIconic(ventana)):
            propietario = wintypes.DWORD()
            usuario.GetWindowThreadProcessId(ventana, ctypes.byref(propietario))
            if propietario.value == pid and usuario.GetWindowTextLengthW(ventana):
                encontrada = True
                if cerrar:
                    usuario.PostMessageW(ventana, 0x0010, 0, 0)  # WM_CLOSE
                else:
                    return False
        return True

    usuario.EnumWindows(buscar, 0)
    return encontrada


def pertenece_al_lanzador(pid, lanzador):
    # Proton puede crear otra sesión sin dejar de ser descendiente del lanzador.
    while pid > 1:
        if pid == lanzador:
            return True
        try:
            if os.getpgid(pid) == lanzador:
                return True
            estado = Path(f"/proc/{pid}/status").read_text(errors="replace")
            padre = next(int(linea.split()[1]) for linea in estado.splitlines()
                         if linea.startswith("PPid:"))
        except (OSError, ValueError, StopIteration):
            return False
        pid = padre
    return False


def es_proceso_ssss(pid):
    with suppress(OSError, UnicodeError):
        return Path(f"/proc/{pid}/comm").read_text().strip().casefold() == "ssss.exe"
    return False


def ventana_linux(wmctrl, entorno, grupo=None):
    salida = subprocess.run((wmctrl, "-lpx"), env=entorno, capture_output=True, text=True,
                            errors="replace", timeout=3)
    if salida.returncode:
        raise OSError("No se pudo consultar la ventana del juego en X11/XWayland.")
    for linea in salida.stdout.splitlines():
        campos = linea.split(maxsplit=5)
        if len(campos) < 5 or campos[1] == "-1":
            continue
        pid = int(campos[2]) if campos[2].isdigit() else 0
        if grupo is not None and not pertenece_al_lanzador(pid, grupo):
            continue
        clase = campos[3].casefold()
        if clase.startswith("ssss.exe.") or clase.endswith(".ssss.exe"):
            return campos[0]
        if pid and es_proceso_ssss(pid):
            return campos[0]
    return None


class ErrorCierreJuego(OSError):
    pass


def cerrar_juego(proceso, wmctrl, entorno):
    try:
        if not LINUX:
            if proceso.poll() is None:
                ventana_windows(proceso.pid, cerrar=True)
                try:
                    proceso.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proceso.terminate()
                    proceso.wait(timeout=3)
            return

        grupo = proceso.pid
        with suppress(OSError, subprocess.TimeoutExpired):
            ventana = ventana_linux(wmctrl, entorno, grupo)
            if ventana:
                subprocess.run((wmctrl, "-ic", ventana), env=entorno, timeout=2,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                # Dale al juego tiempo para guardar y cerrar por su cuenta.
                limite = time.monotonic() + 5
                while time.monotonic() < limite and ventana_linux(wmctrl, entorno, grupo):
                    time.sleep(0.2)

        # El juego de Proton puede seguir vivo en su propio grupo de procesos.
        for archivo in Path("/proc").glob("[0-9]*/comm"):
            pid = int(archivo.parent.name)
            if es_proceso_ssss(pid) and pertenece_al_lanzador(pid, grupo):
                with suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGTERM)

        with suppress(ProcessLookupError):
            os.killpg(grupo, signal.SIGTERM)
        try:
            proceso.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        # El lanzador puede salir antes que algún hijo de Wine o Proton.
        with suppress(ProcessLookupError):
            os.killpg(grupo, signal.SIGKILL)
        proceso.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ErrorCierreJuego(f"No se pudo cerrar SSSS. {error}") from error


def abrir_juego(juego, lanzador, detener, informar):
    comando, entorno = comando_juego(juego, lanzador)
    wmctrl = None
    if LINUX:
        wmctrl = shutil.which("wmctrl")
        if not wmctrl or not entorno.get("DISPLAY"):
            raise OSError("Se necesita wmctrl y una sesión X11/XWayland para detectar la ventana de SSSS.")
        if ventana_linux(wmctrl, entorno):
            raise OSError("Cierra la ventana de SSSS que ya está abierta y vuelve a entrar en la sala.")
    if detener.is_set():
        return
    proceso = subprocess.Popen(comando, cwd=juego.parent, env=entorno, start_new_session=LINUX)
    limite = time.monotonic() + 180
    aviso_pendiente = True
    try:
        while not detener.is_set():
            resultado = proceso.poll()
            if resultado not in (None, 0) or (resultado is not None and not LINUX):
                raise OSError(f"SSSS se cerró antes de mostrar su ventana (código {resultado}).")
            if (ventana_linux(wmctrl, entorno, proceso.pid) if LINUX else ventana_windows(proceso.pid)):
                informar("")
                detener.wait()
                return
            if aviso_pendiente and time.monotonic() >= limite:
                informar("No se ha podido confirmar la ventana de SSSS. Si el juego está abierto, puedes seguir jugando.")
                aviso_pendiente = False
            detener.wait(0.4)
    finally:
        cerrar_juego(proceso, wmctrl, entorno)
