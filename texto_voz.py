"""Comentarios locales en español latino. No se sintetiza durante una pelea."""
import json
from pathlib import Path
import sys
import hashlib
from urllib.request import urlopen
from catalogo_voces import sincronizar
import os
import shutil
import subprocess
import tempfile

from comentarista import baja_prioridad
from discord_cliente import archivo_sesion

VOCES = {"Locutor MX": "piper", "Latina": "es-419", "Grave": "es-419+m3", "Aguda": "es-419+f3"}


def ruta():
    return archivo_sesion().with_name("comentarios.json")


def leer():
    try:
        datos = json.loads(ruta().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"activo": True, "voz": "Locutor MX", "velocidad": 175, "frases": {}}
    if not isinstance(datos, dict) or not isinstance(datos.get("frases"), dict):
        raise ValueError("Revisa el archivo de comentarios personalizados.")
    return datos


def guardar(datos):
    destino = ruta()
    destino.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", dir=destino.parent, encoding="utf-8", delete=False) as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.replace(f.name, destino)


def modelo():
    directorio = Path.home() / ".cache" / "ssss-online"
    directorio.mkdir(parents=True, exist_ok=True)
    nombre = "es_MX-claude-high.onnx"
    for sufijo, huella in [("", "3ef40a71ea63852cd8ab7e6fa7d2ecdcfa67a0b47c9c48e3f10e02ee02083ea0"),
                           (".json", "1afc81f703c0e4cb3b4d7c0dca096b8b54a98806807f0170cf5eb5557723c12d")]:
        destino = directorio / (nombre+sufijo)
        if destino.is_file() and hashlib.sha256(destino.read_bytes()).hexdigest() == huella:
            continue
        url = "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_MX/claude/high/"
        with urlopen(url+destino.name, timeout=30) as entrada:
            contenido = entrada.read(70000000)
        if hashlib.sha256(contenido).hexdigest() != huella:
            raise ValueError("No se pudo verificar la voz neuronal.")
        from catalogo_voces import escribir
        escribir(destino, contenido)
    return directorio / nombre


def sintetizar(texto, voz, velocidad):
    if not texto.strip() or len(texto) > 160:
        raise ValueError("Cada frase debe tener entre 1 y 160 caracteres.")
    if not 130 <= int(velocidad) <= 220:
        raise ValueError("Usa una velocidad entre 130 y 220.")
    if voz == "Locutor MX":
        comando = [sys.executable, "-m", "piper", "-m", str(modelo()),
                   "--length-scale", str(160/int(velocidad)), "-f", "-"]
    else:
        if not shutil.which("espeak-ng"):
            raise RuntimeError("Instala espeak-ng para usar esta voz.")
        comando = ["espeak-ng", "-v", VOCES[voz], "-s", str(velocidad), "-b", "1", "--stdin", "--stdout"]
    wav = subprocess.check_output(baja_prioridad(comando), input=texto.encode("utf-8"), timeout=30)
    return subprocess.check_output(baja_prioridad([
        "ffmpeg", "-v", "error", "-cpucount", "1", "-i", "pipe:0", "-af", "volume=0.3",
        "-ac", "1", "-ar", "24000", "-f", "s16le", "pipe:1"
    ]), input=wav, timeout=8)


def preparar(voces, detener, informar):
    datos = leer()
    grupos = {}
    if not datos.get("activo"):
        return grupos
    informar("Preparando comentarios personalizados")
    indice = -1
    descargadas = set()
    for evento, texto, audio in sincronizar(detener, informar):
        clave = tuple(evento.split("|", 1))
        descargadas.add((evento, texto))
        voces[indice] = audio
        grupos.setdefault(clave, []).append(indice)
        indice -= 1
        if datos.get("alternar"):
            grupos[clave].append(None)
    for evento, frases in datos["frases"].items():
        clave = tuple(evento.split("|", 1))
        for texto in frases:
            if detener.is_set():
                return {}
            if (evento, texto) in descargadas:
                continue
            voces[indice] = sintetizar(texto, datos["voz"], datos["velocidad"])
            grupos.setdefault(clave, []).append(indice)
            indice -= 1
            if datos.get("alternar"):
                grupos[clave].append(None)
    return grupos


def seleccionar(grupos, evento, nombre, original, ultimos):
    # Rotación independiente para que también se escuchen las frases originales
    # cuando el usuario haya elegido alternar.
    clave = (evento, nombre) if (evento, nombre) in grupos else (evento, "")
    if clave not in grupos:
        return original
    opciones = grupos[clave]
    turno = ultimos.get(clave, 0)
    ultimos[clave] = (turno + 1) % len(opciones)
    return opciones[turno] if opciones[turno] is not None else original
