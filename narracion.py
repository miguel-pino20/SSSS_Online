"""Narración local a partir de las barras de vida de SSSS en X11/XWayland."""
import os
import random
import select
import shutil
import socket
import sys
import subprocess
import time
import tempfile
from collections import deque
from statistics import median
from threading import Event

from comentarista import baja_prioridad
import texto_voz
from audio_narracion import Reproductor, precargar
from personajes import ATAQUE, PRIMERO, cargar_nombres, reconocer
from inicio_juego import ventana_linux
from tecnicas import Detector, TECNICAS

FRASES = {
    "inicio": (2, 3, 4, 6, 7),
    "tanteo": (514, 515, 518, 476),
    "parejo": (469, 472, 477, 5),
    "ventaja": (455, 458, 461),
    "tensión": (470, 476, 477),
    "ambiente": (432, 433, 471, 473, 474, 478),
    "golpe": (63, 98, 128, 384),
    "combo": (83, 84, 85, 86, 87, 88, 90),
    "ataque fuerte": (89, 91, 92, 352, 353, 355, 356, 357, 358, 360, 361, 362, 365),
    "poca vida": (8, 61, 62, 456, 457, 460, 462),
    "barra agotada": (94, 96, 97),
}
ANCHO, ALTO = 640, 72
TAM = ANCHO * ALTO * 3


def barras(rgb):
    """Estima dos capas de vida. Ignora escenas sin el marco dorado central."""
    if len(rgb) != TAM:
        return None

    def pixel(x, y):
        i = (y * ANCHO + x) * 3
        return rgb[i:i+3]

    for lado in (290, 338):
        dorados = 0
        for y in range(35, 54, 2):
            for x in range(lado, lado + 12, 2):
                r, g, b = pixel(x, y)
                dorados += r > 115 and r > g + 12 and g > b + 25
        if dorados < 6:
            return None

    vidas = []
    for derecha in (False, True):
        filas = []
        for y in (44, 46, 48):
            verde = naranja = vacio = 0
            for pos in range(126, 286, 2):
                r, g, b = pixel(639-pos if derecha else pos, y)
                if g > 112 and g > r + 55 and g > b + 40:
                    verde += 1
                elif r > 185 and 40 < g < 245 and b < 95 and r > b + 100:
                    naranja += 1
                elif max(r, g, b) < 64:
                    vacio += 1
            if verde + naranja + vacio >= 68:
                filas.append(80 + verde if verde >= 3 else naranja)
        if len(filas) < 2:
            return None
        vidas.append(int(median(filas)))
    return tuple(vidas)


class Combate:
    def __init__(self):
        self.muestras = deque(maxlen=3)
        self.vida = None
        self.ultimo = -100
        self.golpes = [deque(), deque()]
        self.baja = set()
        self.fin = False
        self.nombres = (None, None)
        self.votos = [deque(maxlen=5), deque(maxlen=5)]
        self.revisar = 0
        self.primer_impacto = True
        self.atacante = None
        self.es_primero = False
        self.en_espera = {}
        self.tecnicas = {}
        self.ultimo_lado = None
        self.respuesta = False
        self.lado_voz = None
        self.siguiente = {}
        self.proximo_contexto = None
        self.pausas = 0
        self.pendientes = {}

    def identificar(self, rgb, modelos, ahora):
        if self.vida is None or self.fin or ahora < self.revisar:
            return False
        anteriores = self.nombres
        nombres = list(anteriores)
        for lado, votos in enumerate(self.votos):
            candidato = reconocer(rgb, modelos, lado)
            votos.append(candidato)
            if candidato and votos.count(candidato) >= 3:
                nombres[lado] = candidato
            elif candidato and candidato != anteriores[lado]:
                nombres[lado] = None
        self.nombres = tuple(nombres)
        # Reintentar pronto si hay oclusiones, con menos frecuencia tras confirmar.
        self.revisar = ahora + (4 if all(nombres) else .4)
        return anteriores != self.nombres

    def rotulo(self):
        return " vs ".join(n or "?" for n in self.nombres)

    def actualizar(self, lectura, ahora):
        if lectura is None:
            self.muestras.clear()
            return None
        self.muestras.append(lectura)
        if len(self.muestras) < 3:
            return None
        actual = tuple(median(col) for col in zip(*self.muestras))
        llena = min(actual) >= 153
        if self.vida is None or (llena and (self.fin or min(self.vida) < 130 or ahora-self.ultimo > 10)):
            if not llena:
                # Incorporación durante una pelea. No anunciar el primer golpe.
                if min(actual) < 3 or any(max(col)-min(col) > 5 for col in zip(*self.muestras)):
                    return None
                self.vida = actual
                self.ultimo = ahora
                self.primer_impacto = False
                return None
            self.__init__()
            self.muestras.extend([actual] * 3)
            self.vida = actual
            self.ultimo = ahora
            return "inicio"
        self.ultimo = ahora
        if self.fin:
            return None
        evento = None
        afectados = []
        for i, valor in enumerate(actual):
            perdida = self.vida[i] - valor
            if perdida > 65 and all(abs(v[i]-valor) <= 3 for v in self.muestras):
                # Recuperar la referencia tras una cinemática o un cambio de capa.
                self.vida = tuple(valor if j == i else v for j, v in enumerate(self.vida))
                self.primer_impacto = False
                continue
            if perdida < 3 or perdida > 65:
                continue
            afectados.append(i)
            self.vida = tuple(valor if j == i else v for j, v in enumerate(self.vida))
            golpes = self.golpes[i]
            golpes.append(ahora)
            while golpes and ahora - golpes[0] > 2.2:
                golpes.popleft()
            if valor <= 2:
                self.pendientes.clear()
                self.fin = True
                return "barra agotada"
            if valor <= 26 and i not in self.baja:
                self.pendientes.clear()
                self.baja.add(i)
                return "poca vida"
            if len(golpes) >= 3:
                evento = "combo"
            elif perdida >= 13:
                evento = "ataque fuerte"
            elif not evento:
                evento = "golpe"
        # Agrupar cada serie por atacante. Dos barras que caen en la misma
        # muestra no permiten determinar el orden de los golpes.
        if afectados:
            self.pausas = 0
            lado = 1-afectados[0] if len(afectados) == 1 else None
            previo = self.pendientes.get(lado)
            if previo and evento != "golpe":
                self.pendientes[lado] = (previo[0], evento, previo[2])
            elif not previo and ahora >= self.siguiente.get(lado, 0):
                self.pendientes[lado] = (ahora + .65, evento, self.primer_impacto)
            self.primer_impacto = False

        for lado, (fecha, frase, primero) in list(self.pendientes.items()):
            if ahora < fecha:
                continue
            del self.pendientes[lado]
            if ahora - fecha > 1.5:
                continue
            self.atacante, self.es_primero = lado, primero
            self.siguiente[lado] = ahora + 1.6
            return frase
        return None


def opciones(combate, evento):
    nombre = combate.nombres[combate.atacante] if combate.atacante is not None else None
    return voces_evento(evento, nombre, combate.es_primero)


def voces_evento(evento, nombre, primero, respuesta=False):
    if evento in ("golpe", "combo", "ataque fuerte"):
        if primero and nombre in PRIMERO:
            return (PRIMERO[nombre],)
        if nombre in ATAQUE and (primero or respuesta or evento != "golpe"):
            return ATAQUE[nombre]
    return FRASES[evento]


def siguiente_voz(combate, evento, ahora, libre):
    cola = combate.en_espera
    for lado in list(cola):
        if ahora > cola[lado][0]:
            del cola[lado]
            combate.tecnicas.pop(lado, None)
    if evento:
        impacto = evento in ("golpe", "combo", "ataque fuerte")
        lado = combate.atacante if impacto else None
        primero = impacto and combate.es_primero
        if not impacto:
            cola.clear()
            combate.tecnicas.clear()
        if lado not in cola or (not cola[lado][2] and lado not in combate.tecnicas):
            cola[lado] = (ahora + (4 if primero else 2.7), evento, primero)
    if not libre or not cola:
        return None
    # Priorizar la apertura, luego al rival que contestó durante la voz previa.
    lado = max(cola, key=lambda i: (cola[i][2], i is not None and i != combate.ultimo_lado))
    limite, tipo, primero = cola[lado]
    nombre = combate.nombres[lado] if lado is not None else None
    if primero and lado is not None and not nombre and ahora < limite - 2.5:
        return None
    del cola[lado]
    combate.respuesta = lado is not None and combate.ultimo_lado == 1-lado
    combate.lado_voz = lado
    if lado is not None:
        combate.ultimo_lado = lado
    return tipo, nombre, primero


def vincular_tecnica(combate, evento, detector, ahora):
    # Asociar al golpe detectado, incluso si la locución anterior aún no acaba.
    lado = combate.atacante
    if evento not in ("golpe", "combo", "ataque fuerte") or lado is None:
        return
    nombre = combate.nombres[lado]
    if not nombre or nombre == combate.nombres[1-lado] or lado in combate.tecnicas:
        return
    especial = detector.impacto(nombre, ahora)
    if especial:
        combate.tecnicas[lado] = especial


def comentario(combate, evento, ahora, libre, visible):
    # El comentario de ambiente nunca ocupa la cola de acciones.
    voz = siguiente_voz(combate, evento, ahora, libre)
    if voz:
        combate.proximo_contexto = ahora + random.uniform(6, 8)
        return voz
    if not visible:
        combate.proximo_contexto = None
        return None
    if combate.proximo_contexto is None:
        combate.proximo_contexto = ahora + 7
    if (not libre or combate.fin or not combate.vida or combate.pendientes
            or combate.en_espera or combate.pausas >= 2 or ahora < combate.proximo_contexto):
        return None
    menor, mayor = sorted(combate.vida)
    if menor <= 0:
        return None
    if combate.pausas or menor >= 150:
        tipo = "tanteo"
    elif mayor <= 30:
        tipo = "tensión"
    elif mayor - menor <= 15:
        tipo = "parejo"
    elif mayor - menor >= 52:
        tipo = "ventaja"
    else:
        tipo = "ambiente"
    combate.pausas += 1
    combate.proximo_contexto = ahora + random.uniform(9, 12)
    combate.lado_voz = None
    return tipo, None, False


def elegir_frase(voz, respuesta, recientes):
    evento, nombre, primero = voz
    candidatas = voces_evento(evento, nombre, primero, respuesta)
    if primero and nombre in PRIMERO:
        return candidatas[0]
    for grupo in (candidatas, FRASES[evento]):
        disponibles = [n for n in grupo if n not in recientes]
        if disponibles:
            return random.choice(disponibles)
    return next(n for n in recientes if n in FRASES[evento])


def ventana_oculta(ventana):
    # En XWayland, wmctrl sigue enumerando ventanas minimizadas.
    if not shutil.which("xprop"):
        return False
    consulta = subprocess.run(["xprop", "-id", ventana, "_NET_WM_STATE"],
                              capture_output=True, timeout=3)
    return b"_NET_WM_STATE_HIDDEN" in consulta.stdout


def capturar(ventana, detener, fps=2):
    salida = subprocess.check_output(["wmctrl", "-lG"], text=True, errors="replace", timeout=3)
    for linea in salida.splitlines():
        campos = linea.split()
        if campos and campos[0] == ventana:
            ancho, alto = map(int, campos[4:6])
            break
    else:
        return
    if ancho < 480 or alto <= 0 or abs(ancho/alto - 16/9) > 0.12:
        raise ValueError("Esperando una ventana de SSSS en formato 16:9")
    # Solo las barras y nombres. Conservar las coordenadas del detector.
    x, y = round(ancho * 96/640), round(alto * 32/360)
    region = f"{ancho-2*x}x{round(alto/5)-y}"
    filtro = "scale=448:40:flags=fast_bilinear,pad=640:72:96:32"
    orden = ["ffmpeg", "-nostdin", "-loglevel", "error", "-probesize", "32", "-f", "x11grab",
             "-window_id", ventana, "-draw_mouse", "0", "-framerate", str(fps),
             "-grab_x", str(x), "-grab_y", str(y), "-video_size", region, "-i", os.environ["DISPLAY"],
             "-filter_threads", "1", "-threads", "1", "-vf", filtro, "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    with tempfile.TemporaryFile() as errores, subprocess.Popen(
            baja_prioridad(orden), stdout=subprocess.PIPE, stderr=errores, bufsize=0) as proceso:
        datos = bytearray()
        limite = time.monotonic() + 6
        try:
            while not detener.is_set():
                if time.monotonic() > limite:
                    raise EOFError("Sin imágenes durante seis segundos")
                if not select.select([proceso.stdout], [], [], .25)[0]:
                    continue
                bloque = os.read(proceso.stdout.fileno(), TAM-len(datos))
                if not bloque:
                    errores.seek(0)
                    mensaje = errores.read(1024).decode(errors="replace")
                    raise EOFError(mensaje.strip() or "FFmpeg dejó de enviar imágenes")
                datos.extend(bloque)
                if len(datos) == TAM:
                    limite = time.monotonic() + 6
                    yield barras(datos), datos
                    datos.clear()
        finally:
            proceso.terminate()
            try:
                proceso.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proceso.kill()


MODOS = ("Ligera", "Especiales", "Completa", "Solo captura", "Solo audio")


def narrar(juego, detener, informar=print, modo="Ligera"):
    if not sys.platform.startswith("linux"):
        return _narrar(juego, detener, informar, modo)
    # El kernel libera el identificador incluso si el proceso se cierra a la fuerza.
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as reserva:
        try:
            reserva.bind(f"\0auxiliar-ssss-narracion-{os.getuid()}")
        except OSError as error:
            import errno
            if error.errno != errno.EADDRINUSE:
                raise
            raise RuntimeError("Ya hay un comentarista activo. Detén la otra narración antes de iniciar esta.") from error
        return _narrar(juego, detener, informar, modo)


def _narrar(juego, detener, informar, modo):
    if modo not in MODOS:
        raise ValueError("Modo de narración desconocido")
    if not shutil.which("ffmpeg"):
        raise RuntimeError("Se necesita FFmpeg.")
    if modo != "Solo audio" and (not os.getenv("DISPLAY") or not shutil.which("wmctrl")):
        raise RuntimeError("Se necesita X11/XWayland y wmctrl.")
    if modo == "Solo captura":
        return observar(juego, detener, informar, None, 2)
    indices = set(sum(FRASES.values(), ()) + tuple(PRIMERO.values()) + sum(ATAQUE.values(), ()))
    detector = None
    if modo == "Especiales":
        if not shutil.which("pactl") or not shutil.which("parec"):
            raise RuntimeError("Especiales necesita pactl y parec. Puedes usar Ligera.")
        informar("Preparando técnicas de los personajes")
        detector = Detector(juego, detener)
        indices.update(voz[0] for _, frases in TECNICAS.values() for voz in frases.values())
    if modo == "Solo audio":
        indices = {3, 83, 98}
    voces = precargar(juego, sorted(indices), detener, informar)
    if detener.is_set():
        return
    personalizadas = {}
    if modo != "Solo audio":
        try:
            personalizadas = texto_voz.preparar(voces, detener, informar)
        except (ValueError, KeyError, RuntimeError, OSError, subprocess.SubprocessError) as error:
            informar(f"Texto a voz desactivado. {error}")
        if detener.is_set():
            return
    with Reproductor(voces) as audio:
        if modo == "Solo audio":
            informar("Prueba sin captura · 3 frases")
            for indice in (3, 83, 98):
                if detener.is_set():
                    break
                audio.reproducir(indice)
                if detener.wait(8):
                    break
            return
        try:
            observar(juego, detener, informar, audio, 3 if modo == "Completa" else 2, detector, personalizadas)
        finally:
            if detector:
                detector.cerrar()


def observar(juego, detener, informar, audio, fps, detector=None, personalizadas=None):
    turnos = {}
    try:
        modelos = cargar_nombres(juego) if juego else None
    except (OSError, subprocess.SubprocessError, ValueError):
        modelos = None
    recientes = deque(maxlen=7)
    hablando = False
    respirar = 0
    anterior = None
    estado = None
    fallos = 0
    estado_audio = None
    while not detener.is_set():
        espera = 1
        ventana = ventana_linux("wmctrl", os.environ)
        if not ventana:
            fallos = 0
            aviso = "Esperando la ventana de SSSS"
        elif ventana_oculta(ventana):
            fallos = 0
            aviso = "En pausa. Vuelve al juego para continuar."
        else:
            if ventana != anterior:
                combate = Combate()
                anterior = ventana
            try:
                for lectura, rgb in capturar(ventana, detener, fps):
                    fallos = 0
                    if estado != "activo":
                        combate.ultimo = time.monotonic()
                        informar("Leyendo las barras de vida")
                        estado = "activo"
                    ahora = time.monotonic()
                    evento = combate.actualizar(lectura, ahora)
                    if modelos and lectura is not None and combate.identificar(rgb, modelos, ahora):
                        informar(combate.rotulo())
                    if detector:
                        try:
                            detector.leer(combate.nombres, ahora)
                            conectado = detector.proceso is not None
                            if conectado != estado_audio:
                                informar("Audio de SSSS conectado" if conectado else
                                         "Esperando audio de SSSS. Narración básica activa.")
                                estado_audio = conectado
                            vincular_tecnica(combate, evento, detector, ahora)
                        except (OSError, subprocess.SubprocessError, ValueError) as error:
                            detector.cerrar()
                            detector.proxima = ahora + 15
                            informar(f"Sin audio de técnicas: {error}")
                    libre = audio is None or audio.libre()
                    if hablando and libre:
                        respirar = ahora + .25
                    hablando = not libre
                    voz = comentario(combate, evento, ahora, libre and ahora >= respirar,
                                     lectura is not None)
                    if voz:
                        evento, nombre, primero = voz
                        especial = combate.tecnicas.pop(combate.lado_voz, None)
                        if especial:
                            indice, evento = especial
                            primero = False
                        else:
                            indice = elegir_frase(voz, combate.respuesta, recientes)
                        recientes.append(indice)
                        prefijo = combate.rotulo() if modelos else "Sin plantillas"
                        accion = "primer golpe" if primero else evento
                        if personalizadas:
                            indice = texto_voz.seleccionar(personalizadas, accion, nombre, indice, turnos)
                        autor = ""
                        if combate.lado_voz is not None:
                            autor = f" de P{combate.lado_voz+1}"
                            if nombre:
                                autor += f" ({nombre})"
                        fuente = "texto a voz" if indice < 0 else f"voz {indice}"
                        informar(f"{prefijo} · {accion}{autor} · {fuente}")
                        if audio is not None:
                            audio.reproducir(indice)
                            hablando = True
                aviso = "Esperando la ventana de SSSS"
            except EOFError as error:
                if detener.is_set():
                    break
                # X11 devuelve BadMatch si se minimiza durante una lectura.
                if ventana_oculta(ventana):
                    fallos = 0
                    aviso = "En pausa. Vuelve al juego para continuar."
                else:
                    fallos += 1
                    espera = min(8, 2 ** min(fallos-1, 3))
                    aviso = "Captura en pausa. Reintentando…"
                    if fallos >= 3:
                        aviso = "SSSS no permite leer la ventana. Reintentando…"
                    if fallos == 3:
                        print(f"Captura SSSS: {str(error).splitlines()[0]}", flush=True)
            except ValueError as error:
                aviso = str(error)
            if detector:
                detector.cerrar()
            combate.actualizar(None, time.monotonic())
        if aviso != estado and not detener.is_set():
            informar(aviso)
            estado = aviso
        detener.wait(espera)


if __name__ == "__main__":
    from auxiliar_ssss import localizar_juego
    try:
        narrar(localizar_juego(None, requiere_settings=False), Event())
    except KeyboardInterrupt:
        pass
