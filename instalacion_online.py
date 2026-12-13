"""Prepara una instalación de SSSS a partir de los archivos del paquete online."""
import os
import csv
import subprocess
from pathlib import Path, PureWindowsPath

from configuracion_juego import ajustar_opcion, configurar_online, guardar_ajuste
from partida_base import destino_partida, NOMBRE
from perfil_discord import escribir_perfil

PAQUETE = Path(__file__).resolve().parent / "recursos" / "online"


def ruta_anterior(carpeta):
    """Recupera la ubicación CODEX si se borró el INI y allí sigue el guardado."""
    if (carpeta / "configs.user.ini").exists():
        return None
    destino = destino_partida(carpeta)
    roaming = destino.parents[3]
    base = roaming / "Steam" / "CODEX"
    remote = base / "348710" / "remote"
    if destino.exists() or not remote.is_dir():
        return None
    if not any(p.name.casefold() == NOMBRE.casefold() for p in remote.iterdir()):
        return None
    if os.name == "nt":
        return str(base)
    unidad = next(p for p in base.parents if p.name == "drive_c")
    return str(PureWindowsPath("C:/", *base.relative_to(unidad).parts))


def respaldos_sala(juego):
    carpeta = juego / "steam_settings"
    return [(archivo, archivo.with_name(archivo.name + ".antes-proxy"))
            for archivo in (carpeta / "configs.main.ini", carpeta / "custom_broadcasts.txt")
            if archivo.with_name(archivo.name + ".antes-proxy").is_file()]


def restaurar_sala_al_abrir(juego):
    pendientes = respaldos_sala(juego)
    if not pendientes or os.name != "nt":
        return
    procesos = subprocess.check_output(
        ["tasklist", "/FO", "CSV", "/NH"], text=True, errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=5,
    )
    auxiliares = 0
    for fila in csv.reader(procesos.splitlines()):
        if not fila:
            continue
        nombre = fila[0].casefold()
        if nombre == "ssss.exe":
            return
        if nombre in {"python.exe", "pythonw.exe", "python3.exe"}:
            auxiliares += 1
    # El auxiliar actual es un proceso Python. Si hay otros, deja la
    # restauración manual disponible para evitar tocar una sala activa.
    if auxiliares != 1:
        return
    for archivo, respaldo in pendientes:
        respaldo.replace(archivo)


def activar_personajes(juego):
    parche = juego / "sssspatcher.ini"
    anterior = parche.read_bytes() if parche.exists() else b""
    actualizado = ajustar_opcion(anterior, b"[GENERAL]", b"unlock_characters", b"true")
    guardar_ajuste(parche, anterior, actualizado, ".antes-ssss-online")


def preparar_instalacion(juego, perfil):
    carpeta = juego / "steam_settings"
    if respaldos_sala(juego):
        raise ValueError("Configuración de sala pendiente. Ve a Configuración → Restaurar configuración de sala.")
    archivos = ("steam_api_real.dll", "steam_api.dll", "sssspatcher.ini",
                "steam_settings/steam_appid.txt", "steam_settings/steam_interfaces.txt",
                "steam_settings/configs.main.ini", "steam_settings/configs.app.ini")
    recursos = {nombre: (PAQUETE / nombre).read_bytes() for nombre in archivos}
    ruta = ruta_anterior(carpeta)
    carpeta.mkdir(exist_ok=True)
    for nombre, datos in recursos.items():
        destino = juego / nombre
        if destino.exists() and not nombre.endswith(".dll"):
            continue
        anterior = destino.read_bytes() if destino.exists() else b""
        guardar_ajuste(destino, anterior, datos, ".antes-ssss-online")
    activar_personajes(juego)
    if ruta:
        archivo = carpeta / "configs.user.ini"
        contenido = ajustar_opcion(b"", b"[user::saves]", b"local_save_path", ruta.encode("utf-8"))
        guardar_ajuste(archivo, b"", contenido, ".antes-ssss-online")
    configurar_online(carpeta)
    if perfil is not None:
        escribir_perfil(carpeta, perfil)
    return destino_partida(carpeta)
