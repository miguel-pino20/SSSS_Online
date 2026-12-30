"""Audio precargado para la narración en Linux, sin procesos durante cada frase."""
import ctypes as c
import subprocess
from comentarista import baja_prioridad, leer_frase


class Formato(c.Structure):
    # SDL_AudioSpec de SDL2
    _fields_ = [("freq", c.c_int), ("format", c.c_uint16), ("channels", c.c_uint8),
                ("silence", c.c_uint8), ("samples", c.c_uint16), ("padding", c.c_uint16),
                ("size", c.c_uint32), ("callback", c.c_void_p), ("userdata", c.c_void_p)]


def precargar(juego, indices, detener, informar):
    voces = {}
    for i, indice in enumerate(indices):
        if detener.is_set():
            break
        if i % 10 == 0:
            informar(f"Preparando voces {i}/{len(indices)}")
        comando = ["ffmpeg", "-nostdin", "-v", "error", "-cpucount", "1", "-threads", "1",
                   "-f", "hca", "-i", "pipe:0", "-af", "volume=0.2", "-ac", "1",
                   "-ar", "24000", "-f", "s16le", "pipe:1"]
        voces[indice] = subprocess.check_output(baja_prioridad(comando),
                                                input=leer_frase(juego, indice), timeout=10)
    return voces


class Reproductor:
    def __init__(self, voces):
        self.voces = voces
        self.sdl = c.CDLL("libSDL2-2.0.so.0")
        funciones = {
            "SDL_SetHint": (c.c_int, c.c_char_p, c.c_char_p),
            "SDL_InitSubSystem": (c.c_int, c.c_uint32),
            "SDL_QuitSubSystem": (None, c.c_uint32),
            "SDL_OpenAudioDevice": (c.c_uint32, c.c_char_p, c.c_int, c.POINTER(Formato),
                                    c.POINTER(Formato), c.c_int),
            "SDL_CloseAudioDevice": (None, c.c_uint32),
            "SDL_PauseAudioDevice": (None, c.c_uint32, c.c_int),
            "SDL_GetQueuedAudioSize": (c.c_uint32, c.c_uint32),
            "SDL_QueueAudio": (c.c_int, c.c_uint32, c.c_char_p, c.c_uint32),
            "SDL_GetError": (c.c_char_p,),
        }
        for nombre, (resultado, *args) in funciones.items():
            funcion = getattr(self.sdl, nombre)
            funcion.restype, funcion.argtypes = resultado, args

    def error(self):
        return RuntimeError(self.sdl.SDL_GetError().decode(errors="replace"))

    def __enter__(self):
        # Mantener el manejo de SIGTERM y Ctrl+C del lanzador.
        self.sdl.SDL_SetHint(b"SDL_NO_SIGNAL_HANDLERS", b"1")
        if self.sdl.SDL_InitSubSystem(0x10):
            raise self.error()
        formato = Formato(freq=24000, format=0x8010, channels=1, samples=1024)
        self.dispositivo = self.sdl.SDL_OpenAudioDevice(None, 0, c.byref(formato), None, 0)
        if not self.dispositivo:
            error = self.error()
            self.sdl.SDL_QuitSubSystem(0x10)
            raise error
        self.sdl.SDL_PauseAudioDevice(self.dispositivo, 0)
        return self

    def libre(self):
        return self.sdl.SDL_GetQueuedAudioSize(self.dispositivo) == 0

    def reproducir(self, indice):
        audio = self.voces[indice]
        if self.sdl.SDL_QueueAudio(self.dispositivo, audio, len(audio)):
            raise self.error()

    def __exit__(self, *exc):
        self.sdl.SDL_CloseAudioDevice(self.dispositivo)
        self.sdl.SDL_QuitSubSystem(0x10)
