"""Prueba local de las voces del comentarista de SSSS."""
import shutil
import struct
import subprocess


def leer_frase(juego, indice, banco="ANNOUNCER_VC.awb"):
    with (juego / "localize.cpk").open("rb") as archivo:
        archivo.seek(2064)
        tabla = archivo.read(128 * 1024)
        filas, cadenas = struct.unpack_from(">II", tabla, 8)
        ancho, cantidad = struct.unpack_from(">HI", tabla, 26)
        if tabla[:4] != b"@UTF" or ancho != 28 or filas + 8 + ancho * cantidad > len(tabla):
            raise ValueError("Formato de localize.cpk incompatible.")

        def texto(pos):
            return tabla[8 + cadenas + pos:].partition(b"\0")[0]

        for i in range(cantidad):
            carpeta, nombre, tam, _, offset = struct.unpack_from(">IIIIQ", tabla, 8 + filas + ancho*i)
            if texto(nombre) == banco.encode("ascii") and texto(carpeta) == b"resource/sound/NS":
                break
        else:
            raise ValueError("No se encontró el banco de narración en español latino.")
        base = 2048 + offset
        archivo.seek(base)
        if banco.endswith(".acb"):
            contenido = archivo.read(tam)
            inicio_banco = contenido.find(b"AFS2")
            if inicio_banco < 0:
                raise ValueError("No se encontró el banco de voces del personaje.")
            base += inicio_banco
            tam -= inicio_banco
            archivo.seek(base)
        firma, total, alineacion = struct.unpack("<8sIH2x", archivo.read(16))
        if firma != b"AFS2\x01\x04\x02\0" or not alineacion or not 0 <= indice < total:
            raise ValueError("Banco o número de frase incompatible.")
        archivo.seek(base + 16 + total*2 + indice*4)
        inicio, fin = struct.unpack("<II", archivo.read(8))
        inicio += -inicio % alineacion
        if not inicio < fin <= tam or fin - inicio > 8000000:
            raise ValueError("Límites de audio incorrectos.")
        archivo.seek(base + inicio)
        datos = archivo.read(fin - inicio)
        if not datos.startswith(b"HCA\0") or len(datos) != fin - inicio:
            raise ValueError("Formato de voz incompatible.")
        return datos


def baja_prioridad(orden):
    nice = shutil.which("nice")
    return [nice, "-n", "10", *orden] if nice else orden


def reproducir(juego, indice=0):
    player = shutil.which("ffplay")
    if not player:
        raise RuntimeError("Se necesita ffplay (FFmpeg) para la prueba de audio.")
    subprocess.run(baja_prioridad([player, "-cpucount", "1", "-filter_threads", "1", "-nodisp", "-autoexit", "-loglevel", "error",
                    "-volume", "20", "-f", "hca", "-i", "pipe:0"]),
                   input=leer_frase(juego, indice), check=True, timeout=20)


if __name__ == "__main__":
    from auxiliar_ssss import localizar_juego
    reproducir(localizar_juego(None, requiere_settings=False))
