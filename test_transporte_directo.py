import asyncio
import unittest

from transporte_directo import RedSala


class RedPrueba:
    """Descarta un paquete, retrasa y duplica otros sin alterar sus firmas."""
    def __init__(self, destino, origen):
        self.destino, self.origen = destino, origen
        self.n = 0
        self.perder = set()

    def sendto(self, paquete, direccion):
        self.n += 1
        if self.n in self.perder:
            return
        for i in range(2 if self.n % 7 == 0 else 1):
            self.destino.bucle.call_later(.01 if self.n % 3 == 0 else .001,
                                           self.destino.datagram_received, paquete, self.origen)


class Transporte(unittest.IsolatedAsyncioTestCase):
    async def esperar(self, tarea):
        await asyncio.gather(tarea, return_exceptions=True)

    async def asyncSetUp(self):
        async def eco(lector, escritor):
            try:
                escritor.write(b"listo")
                datos = await lector.read()
                escritor.write(datos[::-1])
                await escritor.drain()
            finally:
                escritor.close()
                await escritor.wait_closed()

        async def servidor(funcion):
            srv = await asyncio.start_server(funcion, "127.0.0.1", 0)
            self.addAsyncCleanup(srv.wait_closed)
            self.addCleanup(srv.close)
            return srv.sockets[0].getsockname()

        juego = await servidor(eco)
        a, b = ("127.0.0.1", 10001), ("127.0.0.1", 10002)
        self.a = RedSala(b, juego, "A", "01"*12, lambda *_: None)
        self.b = RedSala(a, juego, "B", "01"*12, lambda *_: None)
        self.a.connection_made(RedPrueba(self.b, a))
        self.b.connection_made(RedPrueba(self.a, b))
        self.a.red.perder = {1}
        self.puertos = []
        for sala in (self.a, self.b):
            self.puertos.append(await servidor(sala.conexion_local))
            self.addAsyncCleanup(sala.cerrar)
            tarea = asyncio.create_task(sala.mantener(lambda: False))
            self.addAsyncCleanup(self.esperar, tarea)
            self.addCleanup(tarea.cancel)
        for sala in (self.a, self.b):
            await asyncio.wait_for(sala.listo.wait(), 4)

    async def test_tcp_simultaneo(self):
        async def probar(puerto):
            lector, escritor = await asyncio.open_connection(*puerto)
            try:
                self.assertEqual(await lector.readexactly(5), b"listo")
                datos = bytes(range(256))*200
                escritor.write(datos)
                await escritor.drain()
                escritor.write_eof()
                self.assertEqual(await lector.read(), datos[::-1])
            finally:
                escritor.close()
                await escritor.wait_closed()
        for sala in (self.a, self.b):
            sala.red.perder = {sala.red.n + n for n in (1, 8, 20, 50)}
        await asyncio.wait_for(asyncio.gather(*(probar(p) for p in self.puertos)), 12)

    async def test_udp_y_firma(self):
        from unittest.mock import Mock
        self.b.udp_local = Mock()
        self.b.datagram_received(bytes(32) + self.a.cabecera + b"Dfalso", self.b.rival)
        self.a.udp_del_juego(b"partida", self.a.juego)
        await asyncio.sleep(.05)
        self.b.udp_local.sendto.assert_called_with(b"partida", self.b.juego)
        self.assertTrue(all(c.args[0] == b"partida" for c in self.b.udp_local.sendto.call_args_list))


class Grupo(unittest.IsolatedAsyncioTestCase):
    async def test_cuatro_jugadores_udp_real(self):
        from transporte_directo import RedCompartida
        from unittest.mock import Mock
        bucle = asyncio.get_running_loop()
        redes = {}
        enlaces = []
        for puesto in 'ABCD':
            red = RedCompartida(None, None)
            transporte, _ = await bucle.create_datagram_endpoint(lambda: red, local_addr=('127.0.0.1', 0))
            self.addCleanup(transporte.close)
            redes[puesto] = red, transporte
        for puesto, (red, transporte) in redes.items():
            for rival, (_, destino) in redes.items():
                if puesto == rival:
                    continue
                sala = RedSala(destino.get_extra_info('sockname'), ('127.0.0.1', 5000),
                               puesto, 'ab'*12, lambda *_: None, puesto_rival=rival)
                red.enlaces[sala.cabecera_rival] = sala
                sala.connection_made(transporte)
                sala.udp_local = Mock()
                enlaces.append(sala)
        tareas = [asyncio.create_task(s.mantener(lambda: False)) for s in enlaces]
        try:
            await asyncio.wait_for(asyncio.gather(*(s.listo.wait() for s in enlaces)), 3)
            for sala in enlaces:
                sala.udp_del_juego(sala.puesto, sala.juego)
            await asyncio.sleep(.1)
            for sala in enlaces:
                sala.udp_local.sendto.assert_called_once_with(sala.puesto_rival.encode(), sala.juego)
        finally:
            for tarea in tareas:
                tarea.cancel()
            await asyncio.gather(*tareas, return_exceptions=True)
            for sala in enlaces:
                await sala.cerrar()
