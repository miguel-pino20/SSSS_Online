"""Comparación de los nombres dorados del HUD con los PNG de la instalación."""
import shutil
import subprocess

ANCHO, ALTO = 128, 20


def cargar_nombres(juego):
    if not shutil.which("magick"):
        return None
    lados = []
    for lado in ("left", "right"):
        archivos = sorted((juego / "docs" / f"battle_names_{lado}_SP").glob("*.png"))
        if not archivos:
            return None
        datos = subprocess.check_output(["magick", "-limit", "thread", "1", *map(str, archivos),
                                         "-resize", "128x20!", "-depth", "8", "rgba:-"], timeout=10)
        modelos = []
        for i, archivo in enumerate(archivos):
            inicio = i * ANCHO * ALTO * 4
            claro = oscuro = 0
            for j in range(ANCHO * ALTO):
                p = inicio + 4*j
                r, g, b, a = datos[p:p+4]
                if a > 150 and r > 160 and g > 110:
                    claro |= 1 << (j + 8*(j//ANCHO))
                elif a > 175 and g < 90:
                    oscuro |= 1 << (j + 8*(j//ANCHO))
            if claro and oscuro:
                modelos.append((archivo.stem, claro, oscuro))
        lados.append(modelos)
    return lados


def reconocer(rgb, modelos, lado):
    if not modelos:
        return None
    filas = []
    x = 398 if lado else 114
    for y in range(47, 72):
        fila = 0
        for j in range(-4, ANCHO+4):
            p = (y*640+x+j)*3
            r, g, b = rgb[p:p+3]
            if r > 143 and g > 99 and r > b+32:
                fila |= 1 << (j+4)
        filas.append(fila)
    mejores = {}
    for dy in range(6):
        plano = sum(filas[dy+i] << ((ANCHO+8)*i) for i in range(ALTO))
        for dx in range(1,8):
            mascara = plano >> dx
            for nombre, claro, oscuro in modelos[lado]:
                aciertos = (mascara & claro).bit_count()
                fallos = (mascara & oscuro).bit_count()
                valor = aciertos / claro.bit_count() - fallos / oscuro.bit_count()
                if valor > mejores.get(nombre, 0):
                    mejores[nombre] = valor
    ranking = sorted(mejores.items(), key=lambda par: -par[1])
    if ranking and ranking[0][1] >= .69 and (len(ranking) == 1 or ranking[0][1]-ranking[1][1] >= .07):
        return ranking[0][0]
    return None


# Índices de audio del banco NS. Para los protagonistas se usa la constelación clásica.
PRIMERO = {
    "Seiya": 13, "Shiryu": 17, "Hyoga": 19, "Shun": 21, "Ikki": 23,
    "Ichi": 25, "Jabu": 26, "Marin": 27, "Shina": 28, "Orfeo": 29,
    "Mu": 30, "Aldebaran": 31, "Aioria": 32, "Shaka": 33, "Milo": 34,
    "Aioros": 35, "Deathmask": 36, "Shura": 37, "Camus": 38, "Afrodita": 39,
    "Shion": 40, "Dohko": 41, "Gemini": 42, "Saga": 43, "Sorrento": 46,
    "Baian": 47, "Io": 48, "Krishna": 49, "Kaza": 50, "Isaac": 51,
    "Poseidon": 52, "Radmanthys": 53, "Aiacos": 54, "Minos": 55, "Thanatos": 56,
    "Hypnos": 57, "Hades": 58, "Athena": 59, "Julian Solo": 60, "Siegfried": 200,
    "Hagen": 202, "Thor": 204, "Alberich": 206, "Fenrir": 208, "Cid": 210,
    "Bud": 212, "Mime": 214, "Hilda": 216,
}
ATAQUE = {
    "Seiya": (144, 147), "Shiryu": (153,), "Hyoga": (154, 156),
    "Shun": (158,), "Ikki": (164, 165), "Aioria": (181, 182),
    "Milo": (186,), "Shura": (192, 193), "Camus": (194, 195),
    "Mime": (291, 215), "Jabu": (168,), "Ichi": (167,), "Marin": (171,),
    "Shina": (172,), "Orfeo": (175,), "Mu": (176,), "Aldebaran": (178,),
    "Siegfried": (279,), "Thor": (283,), "Alberich": (285,), "Bud": (213,),
    "Shion": (300,), "Dohko": (302,), "Saga": (305,), "Sorrento": (310, 311),
    "Isaac": (322,), "Poseidon": (324,), "Radmanthys": (329,), "Aiacos": (331,),
    "Minos": (333, 334), "Hypnos": (339,), "Hades": (342,),
    "Deathmask": (190,), "Afrodita": (196,), "Hagen": (203,), "Fenrir": (209,),
}
