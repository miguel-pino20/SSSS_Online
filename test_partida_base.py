import tempfile
import unittest
from pathlib import Path

from partida_base import NOMBRE, PENDIENTES, TAM, instalar_partida


class PartidaBaseTest(unittest.TestCase):
    def test_nueva_y_existente(self):
        with tempfile.TemporaryDirectory() as carpeta:
            destino = Path(carpeta) / NOMBRE
            instalar_partida(destino, False, False)
            nueva = destino.read_bytes()
            self.assertEqual(nueva[18332:18496], (3).to_bytes(4, "little") * 41)
            for indice in PENDIENTES:
                self.assertEqual(nueva[indice], 2)
            anterior = bytes(TAM)
            destino.write_bytes(anterior)
            instalar_partida(destino, False, True)
            instalada = destino.read_bytes()
            self.assertEqual(instalada[18332:18496], nueva[18332:18496])
            self.assertEqual(instalada[19332:25334], nueva[19332:25334])
            instalar_partida(destino, False, True)
            copia, = destino.parent.glob("*.respaldo")
            self.assertEqual(copia.read_bytes(), anterior)

    def test_solo_monedas(self):
        with tempfile.TemporaryDirectory() as carpeta:
            destino = Path(carpeta) / NOMBRE
            anterior = bytes(TAM)
            destino.write_bytes(anterior)
            instalar_partida(destino, False, True, solo_monedas=True)
            datos = destino.read_bytes()
            self.assertNotEqual(datos, anterior)
            self.assertEqual(datos[:24976] + datos[24984:], bytes(TAM - 8))
