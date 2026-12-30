"""Instalación inicial del guardado de SSSS en Windows y prefijos Wine."""
import configparser
import getpass
import hashlib
import os
from pathlib import Path, PureWindowsPath
import tempfile

from perfil_discord import abrir_https, url_api_configurada

NOMBRE = "SSSS-SAVEDATA0"
TAM = 25336
HUELLA = "dc6c1b046c62f40dcf91bfb066d0aabfffda6aab3be1abc3e98633d67d9afb79"
RECURSO = Path(__file__).resolve().parent / "recursos" / NOMBRE


def destino_partida(carpeta):
    ini = configparser.ConfigParser(interpolation=None, strict=False)
    ini.read(carpeta / "configs.user.ini", encoding="utf-8-sig")
    valor = ini.get("user::saves", "local_save_path", fallback="").strip()
    if os.name == "nt":
        base = Path(os.path.expandvars(valor)) if valor else Path(os.environ["APPDATA"]) / "GSE Saves"
        if not base.is_absolute():
            base = carpeta.parent / base
    else:
        unidad = next((p for p in carpeta.resolve().parents if p.name == "drive_c"), None)
        if unidad is None:
            raise ValueError("No se pudo identificar el prefijo Wine de la partida.")
        ruta = PureWindowsPath(valor)
        if not valor:
            usuarios = unidad / "users"
            usuario = next((usuarios / u for u in (getpass.getuser(), "steamuser")
                            if (usuarios / u).is_dir()), None)
            if usuario is None:
                raise ValueError("No se encontró el usuario de Wine para instalar la partida.")
            base = usuario / "AppData/Roaming/GSE Saves"
        elif ruta.drive.upper() == "C:" and ruta.is_absolute():
            base = unidad.joinpath(*ruta.parts[1:])
        elif ruta.anchor:
            raise ValueError("La ruta de guardado requiere otra unidad de Wine.")
        else:
            base = carpeta.parent.joinpath(*ruta.parts)
    carpeta_remote = base / "348710" / "remote"
    if carpeta_remote.is_dir():
        candidatos = [p for p in carpeta_remote.iterdir() if p.name.casefold() == NOMBRE.casefold()]
        if len(candidatos) > 1:
            raise ValueError("Hay dos guardados con el mismo nombre en " + str(carpeta_remote))
        if candidatos:
            return candidatos[0]
    return carpeta_remote / NOMBRE


# Bloque atribuido a escenarios por comparación de guardados (41 enteros).
ESCENARIOS = slice(18332, 18496)
# Entradas de tienda que la base deja disponibles (1) en vez de compradas (2).
PENDIENTES = (19444, 19716, 19820, 20020, 20148, 20508, 20532, 20588, 20700, 20724)


def completar_base(base):
    resultado = bytearray(base)
    for indice in PENDIENTES:
        if resultado[indice] == 1:
            resultado[indice] = 2
    return bytes(resultado)


def adaptar_tienda(anterior, base):
    if len(anterior) != TAM:
        if anterior:
            raise ValueError("El tamaño de tu partida es desconocido. Se conservó el archivo.")
        return base
    resultado = bytearray(anterior)
    resultado[19332:25334] = base[19332:25334]
    resultado[ESCENARIOS] = base[ESCENARIOS]
    for inicio in (14476, 14936):
        resultado[inicio:inicio + 8] = base[inicio:inicio + 8]
    return bytes(resultado)


def obtener_partida(online):
    datos = None
    api = url_api_configurada() if online else ""
    if api:
        try:
            with abrir_https(api + "/v1/partida-base", timeout=4) as respuesta:
                datos = respuesta.read(TAM + 1)
        except OSError:
            pass
    origen = "el servidor" if datos is not None else "la copia incluida"
    if datos is None:
        datos = RECURSO.read_bytes()
    if len(datos) != TAM or hashlib.sha256(datos).hexdigest() != HUELLA:
        raise ValueError("La partida base no coincide con el archivo del paquete.")
    return datos, origen


def instalar_si_falta(carpeta, online):
    destino = destino_partida(carpeta)
    if not destino.exists():
        instalar_partida(destino, online, reemplazar=False)


def instalar_partida(destino, online, reemplazar, *, solo_monedas=False):
    datos, origen = obtener_partida(online)
    if not solo_monedas:
        datos = completar_base(datos)
    if solo_monedas and not destino.is_file():
        raise ValueError("Abre SSSS una vez para crear tu partida y ciérralo antes de aplicar las monedas.")
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = None
    respaldo = None
    try:
        with tempfile.NamedTemporaryFile(dir=destino.parent, delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(datos)
        if not solo_monedas:
            try:
                os.link(temporal, destino)
                return f"Partida instalada desde {origen}."
            except FileExistsError:
                pass
        if destino.exists() or solo_monedas:
            if not reemplazar:
                return
            anterior = destino.read_bytes()
            if solo_monedas:
                if len(anterior) != TAM:
                    raise ValueError("El tamaño de tu partida es desconocido.")
                datos = anterior[:24976] + datos[24976:24984] + anterior[24984:]
            else:
                datos = adaptar_tienda(anterior, datos)
            if anterior == datos:
                if solo_monedas:
                    return "La partida ya tiene el saldo del paquete."
                return "La tienda y los desbloqueos ya coinciden con la partida base."
            temporal.write_bytes(datos)
            with tempfile.NamedTemporaryFile(dir=destino.parent, prefix=NOMBRE + ".",
                                             suffix=".respaldo", delete=False) as copia:
                respaldo = Path(copia.name)
                copia.write(anterior)
            temporal.replace(destino)
        mensaje = f"Partida instalada desde {origen}."
        if solo_monedas:
            mensaje = "Se aplicó el saldo de 99.999.999 monedas."
        if respaldo:
            mensaje += f" Respaldo de tu partida anterior: {respaldo}"
        return mensaje
    finally:
        if temporal:
            temporal.unlink(missing_ok=True)
