import unittest
import sys

from narracion import ANCHO, TAM, barras, Combate


def imagen(vida):
    datos = bytearray(TAM)
    for y in range(34, 56):
        for x in range(640):
            pos = min(x, 639-x)
            if 290 <= pos < 302:
                color = (180, 130, 40)
            elif 126 <= pos < 286:
                puntos = vida if x < 320 else 160
                if (286-pos)//2 <= puntos-80:
                    color = (20, 210, 90)
                elif (286-pos)//2 <= puntos:
                    color = (250, 140, 22)
                else:
                    color = (10, 11, 12)
            else:
                continue
            i = (y*ANCHO+x)*3
            datos[i:i+3] = bytes(color)
    return datos


class PruebasNarracion(unittest.TestCase):
    def test_lectura(self):
        self.assertIsNone(barras(bytes(TAM)))
        for vida in (160, 120, 80, 30, 0):
            self.assertEqual(barras(imagen(vida)), (vida, 160))

    def test_eventos(self):
        combate = Combate()
        eventos = []
        muestras = [(160, 31), (150, 2), (145, 2), (140, 30), (100, 30),
                    (60, 12), (23, 30), (0, 15), (160, 5)]
        t = 0
        for vida, repeticiones in muestras:
            for _ in range(repeticiones):
                evento = combate.actualizar((vida, 160), t)
                if evento:
                    eventos.append(evento)
                t += 1/6
        self.assertEqual(eventos, ["inicio", "combo", "ataque fuerte", "ataque fuerte", "poca vida",
                                   "barra agotada", "inicio"])

    def test_cambio_de_escena(self):
        combate = Combate()
        datos = [(160, 160)]*30 + [(0, 160)] + [None]*15 + [(160, 160)]*30
        self.assertEqual([e for i, d in enumerate(datos)
                          if (e := combate.actualizar(d, i/6))], ["inicio"])


class PruebasCaptura(unittest.TestCase):
    def test_recuperar_ventana(self):
        from unittest.mock import Mock, patch
        import narracion as n

        detener = Mock()
        detener.is_set.return_value = False
        estados = []

        def informar(estado):
            estados.append(estado)
            if estado.startswith("Leyendo"):
                detener.is_set.return_value = True

        with patch.dict(n.os.environ, DISPLAY=":0"), patch.object(n.shutil, "which", return_value=True), \
             patch.object(n, "ventana_linux", return_value="0x12"), \
             patch.object(n, "ventana_oculta", side_effect=[True, False, True, False]), \
             patch.object(n, "capturar", side_effect=[EOFError("ventana oculta"), [(None, None)]]) as captura, \
             patch("builtins.print") as terminal:
            n._narrar(None, detener, informar, "Solo captura")
        terminal.assert_not_called()
        self.assertEqual(captura.call_count, 2)
        self.assertTrue(any("En pausa" in estado for estado in estados))
        self.assertEqual(estados[-1], "Leyendo las barras de vida")


class PruebasPersonajes(unittest.TestCase):
    def test_en_curso(self):
        combate = Combate()
        for i in range(3):
            self.assertIsNone(combate.actualizar((72, 160), i/6))
        self.assertEqual(combate.vida, (72, 160))
        self.assertFalse(combate.primer_impacto)

    def test_atacante_y_alternativa(self):
        from narracion import opciones, FRASES
        c = Combate()
        for i in range(3):
            c.actualizar((160, 160), i/6)
        c.nombres = ("Shura", "Ikki")
        for i in range(3):
            c.actualizar((160, 150), 5+i/6)
        evento = c.actualizar((160, 150), 7)
        self.assertEqual(opciones(c, evento), (37,))
        c.nombres = (None, None)
        self.assertEqual(opciones(c, evento), FRASES["golpe"])
        self.assertEqual(opciones(c, "poca vida"), FRASES["poca vida"])

    def test_reintenta_por_lado_y_corrige(self):
        from unittest.mock import patch
        c = Combate()
        c.vida = (160, 160)
        with patch("narracion.reconocer", side_effect=lambda rgb, modelos, lado: rgb[lado]):
            for i in range(3):
                c.identificar(("Shura", None), True, i)
            self.assertEqual(c.rotulo(), "Shura vs ?")
            for i in range(3, 6):
                c.identificar((None, "Ikki"), True, i)
            self.assertEqual(c.rotulo(), "Shura vs Ikki")
            c.identificar(("Shun", "Ikki"), True, 10)
            self.assertIsNone(c.nombres[0])
            for i in (11, 12):
                c.identificar(("Shun", "Ikki"), True, i)
            self.assertEqual(c.rotulo(), "Shun vs Ikki")


class PruebasAudio(unittest.TestCase):
    def test_solo_audio_no_captura(self):
        from unittest.mock import Mock, patch
        import narracion as n
        detener = Mock()
        detener.is_set.return_value = detener.wait.return_value = False
        with patch.object(n.shutil, "which", return_value=True), \
             patch.object(n, "precargar", return_value={}), \
             patch.object(n, "Reproductor") as reproductor, patch.object(n, "capturar") as captura:
            n._narrar(None, detener, Mock(), "Solo audio")
            captura.assert_not_called()
            self.assertEqual(reproductor.return_value.__enter__.return_value.reproducir.call_count, 3)

    def test_cancelar_precarga(self):
        from unittest.mock import Mock, patch
        import narracion as n
        detener = n.Event()
        detener.set()
        with patch.object(n.shutil, "which", return_value=True), patch.object(n, "Reproductor") as audio:
            n._narrar(None, detener, Mock(), "Solo audio")
            audio.assert_not_called()


class PruebasComentarios(unittest.TestCase):
    def test_primer_golpe_durante_apertura(self):
        from narracion import siguiente_voz, voces_evento
        for vida, nombre, indice in [((160, 150), "Shiryu", 17), ((150, 160), "Mime", 214)]:
            c = Combate()
            for i in range(3):
                c.actualizar((160, 160), i/2)
            for i in range(3, 7):
                evento = c.actualizar(vida, i/2)
                self.assertIsNone(siguiente_voz(c, evento, i/2, False))
            c.nombres = ("Shiryu", "Mime")
            voz = siguiente_voz(c, None, 3.5, True)
            self.assertEqual(voz, ("golpe", nombre, True))
            self.assertEqual(voces_evento(*voz), (indice,))
            self.assertIsNone(siguiente_voz(c, None, 4, True))

    def test_sin_nombre_o_con_dano_simultaneo(self):
        from narracion import siguiente_voz, voces_evento, FRASES
        c = Combate()
        c.es_primero = True
        c.atacante = None
        voz = siguiente_voz(c, "golpe", 5, True)
        self.assertEqual(voces_evento(*voz), FRASES["golpe"])
        c.atacante = 1
        self.assertIsNone(siguiente_voz(c, "golpe", 6, False))
        self.assertIsNone(siguiente_voz(c, None, 11, True))

    def test_respuesta_de_ambos_lados(self):
        from narracion import siguiente_voz, voces_evento
        for inicial in (0, 1):
            c = Combate()
            for i in range(3):
                c.actualizar((160, 160), i/2)
            c.nombres = ("Ikki", "Shura")
            # Dos golpes separados por medio segundo, con el audio ocupado.
            for i in range(3, 9):
                lectura = [150, 150]
                if i == 3:
                    lectura[inicial] = 160
                evento = c.actualizar(tuple(lectura), i/2)
                self.assertIsNone(siguiente_voz(c, evento, i/2, False))
            voz = siguiente_voz(c, None, 4, True)
            self.assertEqual(voz, ("golpe", c.nombres[inicial], True))
            voz = siguiente_voz(c, None, 5.5, True)
            self.assertEqual(voz, ("golpe", c.nombres[1-inicial], False))
            self.assertTrue(c.respuesta)
            self.assertEqual(voces_evento(*voz, respuesta=c.respuesta),
                             (192, 193) if inicial == 0 else (164, 165))
            self.assertIsNone(siguiente_voz(c, None, 6, True))

    def test_prioriza_respuesta_si_se_acumulan_golpes(self):
        from narracion import siguiente_voz
        c = Combate()
        c.nombres = ("Ikki", "Shura")
        c.ultimo_lado = 0
        for lado in (1, 0):
            c.atacante = lado
            siguiente_voz(c, "combo", 5, False)
        self.assertEqual(siguiente_voz(c, None, 6, True), ("combo", "Shura", False))
        self.assertEqual(siguiente_voz(c, None, 7, True), ("combo", "Ikki", False))


class PruebasInstancia(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "Reserva local de Linux")
    def test_no_duplicar_y_liberar(self):
        from unittest.mock import patch
        import narracion as n

        def durante_prueba(*args):
            with self.assertRaisesRegex(RuntimeError, "comentarista activo"):
                n.narrar(None, None)

        with patch.object(n.os, "getuid", return_value=f"test-{n.os.getpid()}"), \
             patch.object(n, "_narrar", side_effect=durante_prueba):
            n.narrar(None, None)
            n.narrar(None, None)


class PruebasRitmo(unittest.TestCase):
    def test_comentarios_segun_vida(self):
        from narracion import comentario
        for vida, tipo in [((160,160),"tanteo"), ((80,85),"parejo"), ((65,140),"ventaja"),
                           ((10,20),"tensión"), ((105,130),"ambiente")]:
            c = Combate()
            c.vida = vida
            self.assertIsNone(comentario(c, None, 0, True, True))
            self.assertIsNone(comentario(c, None, 8, False, True))
            self.assertEqual(comentario(c, None, 9, True, True)[0], tipo)
            self.assertEqual(comentario(c, None, 22, True, True)[0], "tanteo")
            self.assertIsNone(comentario(c, None, 40, True, True))

    def test_prioriza_accion_y_respeta_fin(self):
        from narracion import comentario
        c = Combate()
        c.vida = (100, 100)
        c.proximo_contexto = 0
        self.assertEqual(comentario(c, "combo", 8, True, True)[0], "combo")
        self.assertIsNone(comentario(c, None, 30, True, False))
        c.fin = True
        self.assertIsNone(comentario(c, None, 60, True, True))

    def test_variedad(self):
        from narracion import elegir_frase
        self.assertEqual(elegir_frase(("golpe", None, False), False, [63,98,128]),384)
        self.assertEqual(elegir_frase(("golpe","Shiryu",True),False,[17]),17)


class PruebasTecnicas(unittest.TestCase):
    def test_impactos_y_caducidad(self):
        from tecnicas import Detector
        from narracion import vincular_tecnica
        c = Combate()
        c.nombres = ("Shura", "Seiya")
        d = Detector.__new__(Detector)
        for lado, voz in enumerate(((403, "Excalibur"), (369, "Meteoros de Pegaso"))):
            c.atacante = lado
            d.detectadas = {c.nombres[lado]: (10, voz)}
            vincular_tecnica(c, None, d, 11)
            self.assertNotIn(lado, c.tecnicas)
            vincular_tecnica(c, "combo", d, 12)
            self.assertEqual(c.tecnicas.pop(lado), voz)
            self.assertFalse(d.detectadas)
            d.detectadas = {c.nombres[lado]: (10, voz)}
            vincular_tecnica(c, "golpe", d, 14)
            self.assertNotIn(lado, c.tecnicas)

    def test_ignora_otras_aplicaciones(self):
        from unittest.mock import patch
        from tecnicas import salida_juego
        with patch("tecnicas.subprocess.check_output", return_value=b'[{"properties":{"application.name":"Otro"}}]'):
            self.assertIsNone(salida_juego())

    def test_no_atribuir_en_duelo_espejo(self):
        from unittest.mock import Mock
        from narracion import vincular_tecnica
        c = Combate()
        c.nombres = ("Shura", "Shura")
        c.atacante = 0
        d = Mock()
        vincular_tecnica(c, "golpe", d, 1)
        d.impacto.assert_not_called()
