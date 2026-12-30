"""Catálogo local de Jellymangel detrás del proxy HTTPS de SSSS."""
import base64
from contextlib import closing
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import sqlite3
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

BASE = os.getenv("SSSS_VOCES_DB", "/var/lib/ssss-voces/voces.sqlite3")
MAX_AUDIO = 960000


class Error(Exception):
    def __init__(self, codigo, mensaje):
        self.codigo = codigo
        super().__init__(mensaje)


def identificar(auth):
    if not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", auth):
        raise Error(401, "Vincula Discord para sincronizar.")
    peticion = Request("http://127.0.0.1:8765/v1/discord/sesion", data=b"{}",
                       headers={"Authorization": auth, "Content-Type": "application/json"})
    try:
        with urlopen(peticion, timeout=4) as respuesta:
            return json.load(respuesta)["perfil"]
    except HTTPError as exc:
        raise Error(401, "Vuelve a vincular Discord.") from exc


def inicializar():
    with closing(sqlite3.connect(BASE)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS publicas (
            id TEXT PRIMARY KEY, propietario TEXT NOT NULL, autor TEXT NOT NULL,
            clave TEXT NOT NULL, frase TEXT NOT NULL, audio BLOB NOT NULL, fecha INTEGER NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS por_fecha ON publicas(fecha DESC)")


def atender(perfil, accion, datos):
    usuario = perfil["discord_id"]
    with closing(sqlite3.connect(BASE)) as db, db:
        if accion == "lista":
            antes = int(datos.get("antes", 2**63-1))
            if not 0 < antes < 2**63:
                raise ValueError()
            filas = db.execute("SELECT id,clave,frase,autor,propietario,fecha FROM publicas "
                               "WHERE fecha<? ORDER BY fecha DESC LIMIT 201", (antes,)).fetchall()
            registros = [{"id": i, "clave": c, "frase": t, "autor": a, "propia": u == usuario}
                         for i,c,t,a,u,_ in filas[:200]]
            return {"registros": registros, "antes": filas[199][5] if len(filas)>200 else None}
        if accion == "audio":
            fila = db.execute("SELECT audio FROM publicas WHERE id=?", (str(datos.get("id")),)).fetchone()
            if not fila:
                raise Error(404, "La frase ya no existe.")
            return {"audio": base64.b64encode(fila[0]).decode()}
        if accion == "retirar":
            if not db.execute("DELETE FROM publicas WHERE propietario=? AND id=?",
                              (usuario,str(datos.get("id")))).rowcount:
                raise Error(403, "Solo puedes retirar tus propias publicaciones.")
            return {"ok": True}
        if accion != "guardar":
            raise Error(404, "Acción desconocida.")
        clave, frase = datos["clave"], datos["frase"]
        if not isinstance(clave, str) or not re.fullmatch(r"[\w áéíóúñ]{1,64}\|[\w ]{0,40}", clave):
            raise Error(400, "Evento inválido.")
        if not isinstance(frase, str) or not frase.isprintable() or not 1 <= len(frase.strip()) <= 160:
            raise Error(400, "Frase inválida.")
        audio = base64.b64decode(datos["audio"], validate=True)
        if not 1000 <= len(audio) <= MAX_AUDIO or len(audio)%2:
            raise Error(400, "La frase debe durar menos de 20 segundos.")
        identidad = hashlib.sha256((clave+"\0"+frase).encode()+audio).hexdigest()
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM publicas WHERE id=?", (identidad,)).fetchone():
            raise Error(409, "Esta grabación ya está publicada.")
        if db.execute("SELECT count(*) FROM publicas WHERE propietario=?", (usuario,)).fetchone()[0] >= 64:
            raise Error(409, "Ya tienes 64 frases publicadas. Retira una antes de añadir otra.")
        db.execute("INSERT INTO publicas VALUES (?,?,?,?,?,?,?)",
                   (identidad, usuario, perfil["nombre"], clave, frase, audio, time.time_ns()))
        return {"id": identidad}


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        codigo = 200
        try:
            usuario = identificar(self.headers.get("Authorization", ""))
            tam = int(self.headers.get("Content-Length", "0"))
            if not 0 < tam <= 1300000:
                raise ValueError()
            datos = json.loads(self.rfile.read(tam))
            if not isinstance(datos, dict):
                raise ValueError()
            resultado = atender(usuario, self.path.strip("/"), datos)
        except Error as exc:
            codigo, resultado = exc.codigo, {"error": str(exc)}
        except (ValueError, TypeError, KeyError):
            codigo, resultado = 400, {"error": "Petición inválida."}
        except (OSError, sqlite3.Error):
            codigo, resultado = 503, {"error": "Servicio de voces no disponible."}
        cuerpo = json.dumps(resultado, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)


if __name__ == "__main__":
    inicializar()
    ThreadingHTTPServer(("127.0.0.1", 18765), API).serve_forever()
