import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import servidor_voces as servidor
import catalogo_voces as cliente
import texto_voz


class Catalogo(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        db = patch.object(servidor, "BASE", str(self.dir/"prueba.sqlite"))
        db.start()
        self.addCleanup(db.stop)
        servidor.inicializar()
        self.autor = dict(discord_id="1", nombre="Autor")
        self.otro = dict(discord_id="2", nombre="Rival")
        self.pcm = b"\x01\x00"*2000

    def publicar(self, texto):
        return servidor.atender(self.autor, "guardar", dict(clave="inicio|", frase=texto,
            audio=base64.b64encode(self.pcm).decode()))["id"]

    def test_publicacion(self):
        i = self.publicar("¡Empieza la pelea!")
        self.assertFalse(servidor.atender(self.otro,"lista",{})["registros"][0]["propia"])
        with self.assertRaises(servidor.Error):
            servidor.atender(self.otro, "retirar", dict(id=i))
        self.assertTrue(servidor.atender(self.autor, "retirar", dict(id=i))["ok"])

    def test_seleccion(self):
        i = self.publicar("Vamos")
        otro = self.publicar("Adelante")
        def api(accion, **datos):
            return servidor.atender(self.otro, accion, datos)
        with patch.object(cliente, "consultar", side_effect=api) as simulado, \
             patch.object(cliente, "carpeta_local", return_value=self.dir):
            self.assertEqual(cliente.sincronizar(Event(), print), [])
            self.assertFalse((self.dir/otro).exists())
            cliente.actualizar(self.dir, cliente.listar(), {i}, Event(), print)
            self.assertTrue((self.dir/i).exists())
            self.assertFalse((self.dir/otro).exists())
            simulado.reset_mock()
            self.assertEqual(cliente.sincronizar(Event(), print), [("inicio|","Vamos",self.pcm)])
            simulado.assert_called_once_with("lista")
            with patch.object(cliente,"listar",side_effect=OSError()):
                self.assertEqual(len(cliente.sincronizar(Event(), print)),1)
            servidor.atender(self.autor, "retirar", dict(id=i))
            self.assertEqual(cliente.sincronizar(Event(), print), [])
            self.assertFalse((self.dir/i).exists())

    def test_frases_y_turnos(self):
        datos = dict(activo=True,voz="Locutor MX",velocidad=175,alternar=True,
                     frases={"golpe|Ikki":["¡Ikki ataca!"]})
        voces = {}
        with patch.object(texto_voz, "leer",return_value=datos), \
             patch.object(texto_voz,"sincronizar", return_value=[("inicio|","Vamos",self.pcm)]), \
             patch.object(texto_voz,"sintetizar",return_value=self.pcm):
            grupos = texto_voz.preparar(voces,Event(), print)
        turnos = {}
        self.assertEqual(texto_voz.seleccionar(grupos,"golpe","Seiya",98,turnos),98)
        self.assertLess(texto_voz.seleccionar(grupos,"golpe","Ikki",98,turnos),0)
        self.assertEqual(texto_voz.seleccionar(grupos,"golpe","Ikki",98,turnos),98)
        self.assertLess(texto_voz.seleccionar(grupos,"inicio",None,2,turnos),0)
