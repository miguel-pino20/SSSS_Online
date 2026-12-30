"""Reconocimiento local de gritos de técnicas en el audio de salida de SSSS."""
import json
from collections import deque
from threading import Thread
import subprocess

from comentarista import baja_prioridad, leer_frase
from inicio_juego import es_proceso_ssss

# Banco del personaje, índice del grito, índice del comentario de impacto.
TECNICAS = {
    "Shura": ("SRA", {46: (403, "Excalibur"), 55: (404, "Salto de piedra")}),
    "Ikki": ("IKI", {54: (385, "Puño fantasma del Fénix")}),
    "Seiya": ("SEY", {46: (369, "Meteoros de Pegaso"), 49: (370, "Cometa de Pegaso"),
                      52: (371, "Puño rodante de Pegaso")}),
    "Shiryu": ("SRU", {46: (373, "Ascenso del dragón"), 49: (374, "Vuelo del dragón")}),
    "Hyoga": ("HYG", {46: (377, "Polvo de diamantes"), 49: (378, "Trueno de la aurora"),
                      52: (379, "Ejecución de la aurora")}),
    "Shun": ("SYN", {46: (380, "Cadena de Andrómeda"), 49: (381, "Onda de trueno"),
                     55: (383, "Tormenta nebular")}),
    "Camus": ("KMU", {46: (377, "Polvo de diamantes"), 49: (406, "Sarcófago de hielo"),
                      52: (405, "Ejecución de la aurora")}),
    "Saga": ("SGA", {46: (412, "Explosión galáctica"), 52: (411, "Otra dimensión")}),
    "Aioria": ("IOR", {46: (394, "Plasma relámpago"), 49: (395, "Relámpago de voltaje")}),
    "Milo": ("MIR", {46: (399, "Aguja escarlata")}),
    "Mu": ("MUU", {49: (391, "Revolución de estrellas"), 52: (392, "Extinción estelar")}),
    "Shaka": ("SHK", {46: (397, "Transmigración")}),
    "Dohko": ("DOK", {46: (374, "Vuelo del dragón"), 52: (410, "Cien dragones")}),
}


def sonido(juego, codigo, indice):
    datos = leer_frase(juego, indice, f"BT_{codigo}_VC.acb")
    return subprocess.check_output(baja_prioridad([
        "ffmpeg", "-v", "error", "-cpucount", "1", "-f", "hca", "-i", "pipe:0",
        "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"]), input=datos, timeout=5)


def espectro(np, datos):
    onda = np.frombuffer(datos, dtype="<i2").astype("f")
    ventanas = np.lib.stride_tricks.sliding_window_view(onda, 256)[::80]
    energia = np.abs(np.fft.rfft(ventanas * np.hanning(256), axis=1)[:, 4:124])
    bandas = np.log1p(energia.reshape(len(ventanas), 40, 3).max(axis=2))
    bandas -= bandas.mean(axis=1, keepdims=True)
    return (bandas / np.maximum(np.linalg.norm(bandas, axis=1, keepdims=True), 1)).astype("f")


def referencia(np, datos):
    # Comparar medio segundo de la parte más sonora.
    niveles = np.abs(np.frombuffer(datos, dtype="<i2").astype("f"))
    largo = min(4096, len(niveles))
    suma = np.cumsum(np.r_[0, niveles])
    inicio = int(np.argmax(suma[largo:] - suma[:-largo]))
    return espectro(np, datos[2*inicio:2*(inicio+largo)])


def reconocer(np, muestras, referencias):
    candidatos = []
    for voz, patron in referencias.items():
        if len(muestras) < len(patron):
            continue
        ventanas = np.lib.stride_tricks.sliding_window_view(muestras, len(patron), axis=0)
        ajuste = np.einsum("ijt,tj->i", ventanas, patron) / len(patron)
        candidatos.append((float(ajuste.max()), voz))
    candidatos.sort(reverse=True)
    if candidatos and candidatos[0][0] > .63 and (len(candidatos) < 2 or candidatos[0][0]-candidatos[1][0] > .07):
        return candidatos[0][1]


def salida_juego():
    def lista(tipo):
        return json.loads(subprocess.check_output(["pactl", "-f", "json", "list", tipo],
                                                  timeout=2, stderr=subprocess.DEVNULL))
    for flujo in lista("sink-inputs"):
        info = flujo.get("properties", {})
        pid = str(info.get("application.process.id", ""))
        if not ((pid.isdecimal() and es_proceso_ssss(int(pid))) or
                str(info.get("application.process.binary", "")).lower() == "ssss.exe"):
            continue
        for salida in lista("sinks"):
            monitor = salida.get("monitor_source")
            if salida["index"] == flujo["sink"] and isinstance(monitor, str) and monitor.endswith(".monitor"):
                return int(flujo["index"]), monitor


class Detector:
    def __init__(self, juego, detener):
        import numpy as np
        self.np = np
        self.modelos = {}
        self.proceso = None
        self.proxima = 0
        self.bloques = deque(maxlen=32)
        self.datos = b""
        self.ultima = {}
        self.detectadas = {}
        for nombre, (codigo, frases) in TECNICAS.items():
            for indice, voz in frases.items():
                if detener.is_set():
                    return
                patron = referencia(np, sonido(juego, codigo, indice))
                self.modelos.setdefault(nombre, {})[voz] = patron

    def cerrar(self):
        if self.proceso:
            self.proceso.terminate()
            try:
                self.proceso.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proceso.kill()
                self.proceso.wait()
            self.lector.join(timeout=1)
            self.proceso.stdout.close()
            self.proceso = None
        self.datos = b""
        self.detectadas.clear()
        self.bloques.clear()

    def _escuchar(self, canal):
        while bloque := canal.read(1600):
            self.bloques.append(bloque)

    def leer(self, nombres, ahora):
        if self.proceso and self.proceso.poll() is not None:
            self.cerrar()
        if not self.proceso:
            if ahora < self.proxima:
                return
            self.proxima = ahora + 10
            destino = salida_juego()
            if not destino:
                return
            indice, monitor = destino
            self.proceso = subprocess.Popen(baja_prioridad([
                "parec", "-d", monitor, f"--monitor-stream={indice}", "--raw",
                "--format=s16le", "--rate=8000", "--channels=1", "--latency-msec=100"]),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            self.lector = Thread(target=self._escuchar, args=(self.proceso.stdout,), daemon=True)
            self.lector.start()
        bloque = b"".join(self.bloques.popleft() for _ in range(len(self.bloques)))
        if not bloque:
            return
        self.datos = (self.datos + bloque)[-25600:]
        if len(self.datos) < 8192 or not any(n in self.modelos for n in nombres):
            return
        muestras = espectro(self.np, self.datos[:len(self.datos)//2*2])
        for nombre in set(nombres):
            voz = reconocer(self.np, muestras, self.modelos.get(nombre, {}))
            if voz and ahora-self.ultima.get(voz, -10) > 2:
                self.detectadas[nombre] = (ahora, voz)
                self.ultima[voz] = ahora

    def impacto(self, nombre, ahora):
        resultado = self.detectadas.pop(nombre, None)
        if resultado and ahora-resultado[0] <= 3:
            return resultado[1]
