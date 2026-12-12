"""Ajustes persistentes de SSSS para la tarjeta y la clasificación en línea."""

import json
import re
import shutil
import tempfile

ESTADISTICAS_TARJETA = ("constellation", "hasData")
CONECTIVIDAD = b"[main::connectivity]"


def ajustar_conectividad(contenido, clave, valor):
    return ajustar_opcion(contenido, CONECTIVIDAD, clave, valor)


def ajustar_opcion(contenido, encabezado, clave, valor):
    linea = clave + b"=" + valor
    salto = b"\r\n" if b"\r\n" in contenido else b"\n"
    seccion = re.search(rb"(?im)^(?:\xef\xbb\xbf)?" + re.escape(encabezado) + rb"[ \t]*\r?$",
                        contenido)
    if seccion is None:
        prefijo = contenido.rstrip(b"\r\n") + salto * 2 if contenido else b""
        return prefijo + encabezado + salto + linea + salto

    inicio = contenido.find(b"\n", seccion.start())
    if inicio == -1:
        return contenido.rstrip(b"\r\n") + salto + linea + salto
    inicio += 1
    resto = contenido[inicio:]
    siguiente = re.search(rb"(?m)^[ \t]*\[", resto)
    fin = siguiente.start() if siguiente else len(resto)
    patron = rb"(?im)^[ \t]*" + re.escape(clave) + rb"[ \t]*=[^\r\n]*"
    cuerpo, cambios = re.subn(patron, lambda _: linea, resto[:fin])
    if not cambios:
        cuerpo = linea + salto + cuerpo
    return contenido[:inicio] + cuerpo + resto[fin:]


def configurar_estadisticas(contenido):
    datos = json.loads(contenido.decode("utf-8-sig")) if contenido.strip() else []
    if isinstance(datos, list):
        elementos = datos
    elif isinstance(datos, dict):
        elementos = list(datos.values())
    else:
        raise ValueError("stats.json debe contener una lista o un objeto de estadísticas.")
    nombres = {item["name"].casefold() for item in elementos
               if isinstance(item, dict) and isinstance(item.get("name"), str)}
    faltantes = [{"name": nombre, "type": "int", "default": "0"}
                 for nombre in ESTADISTICAS_TARJETA if nombre.casefold() not in nombres]
    if not faltantes:
        return contenido
    if isinstance(datos, list):
        datos.extend(faltantes)
    else:
        for item in faltantes:
            clave = item["name"]
            while clave in datos:
                clave += "_"
            datos[clave] = item
    return (json.dumps(datos, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def guardar_ajuste(archivo, anterior, nuevo, sufijo):
    if nuevo == anterior:
        return
    respaldo = archivo.with_name(archivo.name + sufijo)
    if archivo.exists():
        try:
            with respaldo.open("xb") as copia:
                copia.write(anterior)
        except FileExistsError:
            pass

    with tempfile.NamedTemporaryFile(dir=archivo.parent, delete=False) as temporal:
        ruta_temporal = archivo.parent / temporal.name
        try:
            temporal.write(nuevo)
            temporal.close()
            if archivo.exists():
                shutil.copymode(archivo, ruta_temporal)
            ruta_temporal.replace(archivo)
        finally:
            ruta_temporal.unlink(missing_ok=True)


def configurar_idioma(carpeta):
    archivo = carpeta / "configs.user.ini"
    anterior = archivo.read_bytes() if archivo.exists() else b""
    nuevo = ajustar_opcion(anterior, b"[user::general]", b"language", b"spanish")
    guardar_ajuste(archivo, anterior, nuevo, ".antes-idioma")


def configurar_online(carpeta):
    config = carpeta / "configs.main.ini"
    estadisticas = carpeta / "stats.json"
    for nombre in (config.name, "custom_broadcasts.txt"):
        respaldo = carpeta / (nombre + ".antes-proxy")
        if respaldo.exists():
            raise OSError(f"Quedó un respaldo pendiente. Restáuralo antes de continuar: {respaldo}")

    ini_anterior = config.read_bytes() if config.exists() else b""
    stats_anteriores = estadisticas.read_bytes() if estadisticas.exists() else b""
    try:
        stats_nuevas = configurar_estadisticas(stats_anteriores)
    except ValueError as error:
        raise ValueError(f"No se pudo leer {estadisticas}: {error}") from error
    ini_nuevo = ajustar_conectividad(ini_anterior, b"share_leaderboards_over_network", b"1")
    guardar_ajuste(estadisticas, stats_anteriores, stats_nuevas, ".antes-ssss-online")
    guardar_ajuste(config, ini_anterior, ini_nuevo, ".antes-ssss-online")
    configurar_idioma(carpeta)
