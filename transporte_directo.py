"""Reenvío local de SSSS sobre el socket UDP abierto entre los jugadores."""

import asyncio
from contextlib import AsyncExitStack, suppress
from datetime import datetime, timedelta, timezone
import hmac
import socket
import ssl
from struct import Struct

from aioquic.asyncio import QuicConnectionProtocol
from aioquic.asyncio.server import QuicServer
from aioquic.quic import events
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.connection import QuicConnection
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

PREFIJO = b"SSSS-DIRECTO2"
SILENCIO_MAXIMO = 30
TAM_BLOQUE = 16 * 1024
VENTANA = 16
CABECERA = Struct("!H")
FIN = 0
ACUSE = 65535
MAX_CONEXIONES = 16


def configuracion_quic(cliente):
    config = QuicConfiguration(is_client=cliente, alpn_protocols=["ssss-directo/2"],
                               idle_timeout=SILENCIO_MAXIMO)
    if cliente:
        # El canal de datagramas autentica los paquetes QUIC con el código de sala.
        config.verify_mode = ssl.CERT_NONE
    else:
        llave = ec.generate_private_key(ec.SECP256R1())
        nombre = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "SSSS directo")])
        ahora = datetime.now(timezone.utc)
        config.private_key = llave
        config.certificate = (x509.CertificateBuilder()
                              .subject_name(nombre).issuer_name(nombre)
                              .public_key(llave.public_key())
                              .serial_number(x509.random_serial_number())
                              .not_valid_before(ahora - timedelta(minutes=5))
                              .not_valid_after(ahora + timedelta(days=1))
                              .sign(llave, hashes.SHA256()))
    return config


async def enlazar_tcp(lector_tcp, escritor_tcp, lector_quic, escritor_quic):
    """Envía bloques acotados y conserva el cierre independiente de cada sentido."""
    creditos = asyncio.BoundedSemaphore(VENTANA)
    fin_remoto = asyncio.Event()
    pendientes = 0

    async def enviar():
        nonlocal pendientes
        while True:
            await creditos.acquire()
            datos = await lector_tcp.read(TAM_BLOQUE)
            if not datos:
                escritor_quic.write(CABECERA.pack(FIN))
                await fin_remoto.wait()
                # El FIN de QUIC se envía después de todos los acuses al rival.
                escritor_quic.write_eof()
                return
            pendientes += 1
            escritor_quic.write(CABECERA.pack(len(datos)) + datos)

    async def recibir():
        nonlocal pendientes
        while True:
            try:
                cabecera = await lector_quic.readexactly(CABECERA.size)
            except asyncio.IncompleteReadError as error:
                if error.partial or not fin_remoto.is_set() or pendientes:
                    raise ConnectionError("El flujo TCP se cerró antes de completar el envío.") from error
                return
            tam, = CABECERA.unpack(cabecera)
            if tam == ACUSE and pendientes:
                pendientes -= 1
                creditos.release()
            elif tam == FIN and not fin_remoto.is_set():
                escritor_tcp.write_eof()
                fin_remoto.set()
            elif 0 < tam <= TAM_BLOQUE and not fin_remoto.is_set():
                escritor_tcp.write(await lector_quic.readexactly(tam))
                await escritor_tcp.drain()
                escritor_quic.write(CABECERA.pack(ACUSE))
            else:
                raise ConnectionError("El rival envió una trama TCP inválida.")

    tareas = [asyncio.create_task(enviar()), asyncio.create_task(recibir())]
    try:
        await asyncio.gather(*tareas)
    finally:
        for tarea in tareas:
            tarea.cancel()
        await asyncio.gather(*tareas, return_exceptions=True)


class QuicSala(QuicConnectionProtocol):
    def __init__(self, quic, sala, stream_handler=None):
        super().__init__(quic, stream_handler=stream_handler)
        self.sala = sala

    def quic_event_received(self, evento):
        super().quic_event_received(evento)
        if isinstance(evento, events.HandshakeCompleted):
            self.sala.quic = self
            self.sala.listo.set()
            self.sala.informar("listo", "Enlace directo listo. Abre SSSS para probar UDP y TCP.")
        elif isinstance(evento, events.ConnectionTerminated) and self.sala.quic is self:
            self.sala.terminado.set()
        elif isinstance(evento, events.StreamReset):
            lector = self._stream_readers.get(evento.stream_id)
            if lector is not None:
                lector.set_exception(ConnectionResetError("El rival cerró el flujo TCP."))

    def abortar_flujo(self, escritor):
        identificador = escritor.get_extra_info("stream_id")
        with suppress(ValueError, AssertionError):
            self._quic.reset_stream(identificador, error_code=1)
        with suppress(ValueError, AssertionError):
            self._quic.stop_stream(identificador, error_code=1)
        self.transmit()


class RedSala(asyncio.DatagramProtocol):
    def __init__(self, rival, juego, jugador, codigo, informar, puesto_rival=None):
        self.rival = rival
        self.juego = juego
        self.informar = informar
        self.clave = bytes.fromhex(codigo)
        self.cabecera = PREFIJO + jugador.encode("ascii")
        puesto_rival = puesto_rival or ("B" if jugador == "A" else "A")
        self.cabecera_rival = PREFIJO + puesto_rival.encode("ascii")
        self.cliente = jugador < puesto_rival
        self.config = configuracion_quic(self.cliente)
        self.bucle = asyncio.get_running_loop()
        self.ultimo = self.bucle.time()
        self.sonda = asyncio.Event()
        self.listo = asyncio.Event()
        self.terminado = asyncio.Event()
        self.quic = None
        self.red = None
        self.udp_local = None
        self.enviados = self.recibidos = self.descartados = self.tcp = 0
        self.flujos = set()

    def connection_made(self, transporte):
        self.red = transporte
        if self.cliente:
            self.extremo = QuicSala(QuicConnection(configuration=self.config), self,
                                    self.flujo_remoto)
        else:
            self.extremo = QuicServer(configuration=self.config,
                                      create_protocol=self.crear_protocolo,
                                      stream_handler=self.flujo_remoto)
        self.extremo.connection_made(TransporteQuic(self))

    def crear_protocolo(self, quic, stream_handler=None):
        return QuicSala(quic, self, stream_handler)

    def enviar(self, tipo, datos=b""):
        mensaje = self.cabecera + tipo + datos
        self.red.sendto(hmac.digest(self.clave, mensaje, "sha256") + mensaje, self.rival)

    def datagram_received(self, datos, direccion):
        if direccion != self.rival:
            return
        firma, mensaje = datos[:32], datos[32:]
        if (not mensaje.startswith(self.cabecera_rival)
                or not hmac.compare_digest(firma, hmac.digest(self.clave, mensaje, "sha256"))):
            return
        carga = mensaje[len(self.cabecera_rival):]
        if carga == b"H":
            self.ultimo = self.bucle.time()
            if not self.sonda.is_set():
                self.sonda.set()
                self.enviar(b"H")
                if self.cliente:
                    self.extremo.connect(self.rival)
        elif carga.startswith(b"Q") and (not self.cliente or self.sonda.is_set()):
            self.ultimo = self.bucle.time()
            self.extremo.datagram_received(carga[1:], direccion)
        elif carga.startswith(b"D") and self.listo.is_set():
            self.ultimo = self.bucle.time()
            self.udp_local.sendto(carga[1:], self.juego)
            self.recibidos += 1

    def udp_del_juego(self, datos, origen):
        if not self.listo.is_set():
            return
        if origen == self.juego and len(datos) <= 65507 - 32 - len(self.cabecera) - 1:
            self.enviar(b"D", datos)
            self.enviados += 1
        else:
            self.descartados += 1

    def flujo_remoto(self, lector, escritor):
        self.iniciar_flujo(None, None, lector, escritor)

    def conexion_local(self, lector, escritor):
        self.iniciar_flujo(lector, escritor, None, None)

    def iniciar_flujo(self, lector_tcp, escritor_tcp, lector_quic, escritor_quic):
        if not self.listo.is_set() or len(self.flujos) >= MAX_CONEXIONES:
            if escritor_tcp is not None:
                escritor_tcp.close()
            if escritor_quic is not None:
                escritor_quic.close()
            return
        tarea = asyncio.create_task(self.reenviar_tcp(lector_tcp, escritor_tcp,
                                                      lector_quic, escritor_quic))
        self.flujos.add(tarea)
        tarea.add_done_callback(self.flujos.discard)

    async def reenviar_tcp(self, lector_tcp, escritor_tcp, lector_quic, escritor_quic):
        abortar = True
        try:
            if escritor_quic is None:
                lector_quic, escritor_quic = await self.quic.create_stream()
                # Reserva el flujo ahora, incluso si el juego espera una respuesta primero.
                escritor_quic.write(b"\x01")
            else:
                inicio = await asyncio.wait_for(lector_quic.readexactly(1), timeout=5)
                if inicio != b"\x01":
                    raise ConnectionError("Apertura TCP inválida.")
                lector_tcp, escritor_tcp = await asyncio.wait_for(
                    asyncio.open_connection(*self.juego), timeout=5)
            self.tcp += 1
            if self.tcp == 1:
                self.informar("detalle", "Primera conexión TCP de SSSS en reenvío directo.")
            await enlazar_tcp(lector_tcp, escritor_tcp, lector_quic, escritor_quic)
            abortar = False
        except (OSError, EOFError, asyncio.TimeoutError) as error:
            self.informar("detalle", f"Conexión TCP de SSSS cerrada: {error}")
        finally:
            if abortar and escritor_quic is not None:
                self.quic.abortar_flujo(escritor_quic)
            if escritor_tcp is not None:
                escritor_tcp.close()
                with suppress(OSError):
                    await escritor_tcp.wait_closed()

    async def mantener(self, cancelado):
        inicio = self.bucle.time()
        proximo_estado = inicio + 10
        while not cancelado():
            ahora = self.bucle.time()
            if ahora - self.ultimo >= SILENCIO_MAXIMO:
                raise OSError("El rival dejó de responder por UDP directo.")
            if not self.listo.is_set() and ahora - inicio >= SILENCIO_MAXIMO:
                raise OSError("No se completó QUIC. Usen la misma versión de Descubrir.")
            if self.terminado.is_set():
                raise OSError("Se cerró el enlace QUIC directo.")
            self.enviar(b"H")
            if ahora >= proximo_estado and self.listo.is_set():
                self.informar("detalle",
                              f"UDP juego → rival: {self.enviados} | rival → juego: {self.recibidos}"
                              f" | descartados: {self.descartados} | conexiones TCP: {self.tcp}")
                self.quic._quic.send_ping(0)
                self.quic.transmit()
                proximo_estado = ahora + 10
            await asyncio.sleep(1 if self.listo.is_set() else 0.25)

    async def cerrar(self):
        self.listo.clear()
        activos = list(self.flujos)
        for tarea in activos:
            tarea.cancel()
        await asyncio.gather(*activos, return_exceptions=True)
        self.extremo.close()


class TransporteQuic:
    def __init__(self, sala):
        self.sala = sala

    def sendto(self, datos, direccion):
        self.sala.enviar(b"Q", datos)

    def close(self):
        pass


class UDPJuego(asyncio.DatagramProtocol):
    def __init__(self, sala):
        self.sala = sala

    def datagram_received(self, datos, direccion):
        self.sala.udp_del_juego(datos, direccion)


async def transportar(red, rival, local, escucha_tcp, puerto_juego, jugador, codigo, *,
                      informar, cancelado):
    bucle = asyncio.get_running_loop()
    sala = RedSala(rival, ("127.0.0.1", puerto_juego), jugador, codigo, informar)
    red.setblocking(False)
    local.setblocking(False)
    escucha_tcp.setblocking(False)
    servidor = await asyncio.start_server(sala.conexion_local, sock=escucha_tcp)
    async with servidor:
        sala.udp_local, _ = await bucle.create_datagram_endpoint(lambda: UDPJuego(sala),
                                                                 sock=local)
        try:
            transporte, _ = await bucle.create_datagram_endpoint(lambda: sala, sock=red)
            try:
                try:
                    await sala.mantener(cancelado)
                finally:
                    await sala.cerrar()
            finally:
                transporte.close()
        finally:
            sala.udp_local.close()


class RedCompartida(asyncio.DatagramProtocol):
    def __init__(self, enlaces):
        self.enlaces = {enlace.rival: enlace for enlace in enlaces}

    def connection_made(self, transporte):
        for enlace in self.enlaces.values():
            enlace.connection_made(transporte)

    def datagram_received(self, datos, direccion):
        enlace = self.enlaces.get(direccion)
        if enlace is not None:
            enlace.datagram_received(datos, direccion)


async def transportar_grupo(red, rivales, proxies, puerto_juego, puesto, codigo, *,
                            informar, cancelado):
    bucle = asyncio.get_running_loop()
    red.setblocking(False)
    juego = "127.0.0.1", puerto_juego
    enlaces = {}

    def detalle(tipo, texto):
        if tipo == "detalle":
            informar(tipo, texto)

    async with AsyncExitStack() as recursos:
        for rival, direccion in rivales.items():
            enlace = RedSala(direccion, juego, puesto, codigo, detalle, puesto_rival=rival)
            enlaces[rival] = enlace
            udp, tcp = proxies[rival]
            udp.setblocking(False)
            tcp.setblocking(False)
            servidor = await asyncio.start_server(enlace.conexion_local, sock=tcp)
            await recursos.enter_async_context(servidor)
            enlace.udp_local, _ = await bucle.create_datagram_endpoint(
                lambda sala=enlace: UDPJuego(sala), sock=udp)
            recursos.callback(enlace.udp_local.close)

        red_grupo = RedCompartida(enlaces.values())
        transporte, _ = await bucle.create_datagram_endpoint(lambda: red_grupo, sock=red)
        recursos.callback(transporte.close)
        tareas = {asyncio.create_task(enlace.mantener(cancelado)): rival
                  for rival, enlace in enlaces.items()}
        listo = False
        try:
            while tareas and not cancelado():
                terminadas, _ = await asyncio.wait(tareas, timeout=0.2,
                                                  return_when=asyncio.FIRST_COMPLETED)
                for tarea in terminadas:
                    rival = tareas.pop(tarea)
                    enlace = enlaces[rival]
                    error = tarea.exception()
                    red_grupo.enlaces.pop(enlace.rival, None)
                    await enlace.cerrar()
                    if error and not listo and not cancelado():
                        raise OSError(f"No se pudo conectar con el jugador {rival}: {error}") from error
                    if listo and not cancelado():
                        informar("ocupacion", len(tareas) + 1)
                        informar("detalle", f"El jugador {rival} salió de la sala.")
                if not listo and tareas and all(enlace.listo.is_set() for enlace in enlaces.values()):
                    listo = True
                    informar("listo", "Enlaces directos listos. Abre SSSS.")
            if listo and not cancelado():
                raise OSError("Los demás jugadores salieron de la sala.")
        finally:
            for tarea in tareas:
                tarea.cancel()
            await asyncio.gather(*tareas, return_exceptions=True)
            for rival in tareas.values():
                await enlaces[rival].cerrar()
