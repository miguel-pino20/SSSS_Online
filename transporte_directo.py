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

from prueba_udp_directa import RutaRival, leer_miembros

PREFIJO = b"SSSS-DIRECTO2"
SILENCIO_MAXIMO = 30
TAM_BLOQUE = 16 * 1024
VENTANA = 16
CABECERA = Struct("!H")
FIN = 0
ACUSE = 65535
MAX_CONEXIONES = 16
ESPERA_RUTA_LOCAL = 1.25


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
            self.sala.informar("rutas", self.sala.resumen_ruta())
        elif isinstance(evento, events.PingAcknowledged) and evento.uid == self.sala.sonda_ping:
            self.sala.ping_ms = (self.sala.bucle.time() - self.sala.envio_ping) * 1000
            self.sala.medicion_ping = self.sala.bucle.time()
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
    def __init__(self, rival, juego, jugador, codigo, informar, puesto_rival=None, nombre=""):
        self.rutas = rival if isinstance(rival, RutaRival) else None
        self.rival = None if self.rutas else rival
        self.elegida = None
        self.publica_confirmada = None
        self.juego = juego
        self.informar = informar
        self.clave = bytes.fromhex(codigo)
        self.cabecera = PREFIJO + jugador.encode("ascii")
        puesto_rival = puesto_rival or ("B" if jugador == "A" else "A")
        self.cabecera_rival = PREFIJO + puesto_rival.encode("ascii")
        self.puesto = jugador.encode("ascii")
        self.puesto_rival = puesto_rival
        self.nombre = nombre[:40]
        self.nombre_rival = ""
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
        self.sonda_ping = 0
        self.envio_ping = self.medicion_ping = 0
        self.ping_ms = None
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

    def resumen_ruta(self):
        medio = "Wi-Fi / LAN" if self.rutas and self.rival == self.rutas.local else "Internet"
        return f"{self.puesto_rival}: {medio}"

    def resumen_ping(self):
        nombre = self.nombre_rival or f"Jugador {self.puesto_rival}"
        if self.ping_ms is None or self.bucle.time() - self.medicion_ping >= 10:
            return f"{nombre}: midiendo"
        return f"{nombre}: {self.ping_ms:.0f} ms"

    def enviar(self, tipo, datos=b"", *, direccion=None):
        mensaje = self.cabecera + tipo + datos
        self.red.sendto(hmac.digest(self.clave, mensaje, "sha256") + mensaje,
                        self.rival if direccion is None else direccion)

    def enviar_ruta(self, clase, direccion):
        self.enviar(b"R", self.cabecera_rival[-1:] + clase, direccion=direccion)

    def tramitar_ruta(self, clase, direccion):
        if clase == b"P" and self.rival is None:
            self.enviar_ruta(b"V", direccion)
        elif clase == b"V" and self.cliente and self.elegida is None:
            if direccion == self.rutas.local:
                self.elegida = direccion
            elif self.publica_confirmada is None:
                self.publica_confirmada = self.bucle.time()
        elif clase == b"S" and not self.cliente and self.rival in (None, direccion):
            self.rival = direccion
            self.enviar_ruta(b"A", direccion)
        elif clase == b"A" and self.cliente and direccion == self.elegida:
            self.rival = direccion

    def sondear_rutas(self, ahora):
        if (self.cliente and self.elegida is None and self.publica_confirmada is not None
                and ahora - self.publica_confirmada >= ESPERA_RUTA_LOCAL):
            self.elegida = self.rutas.publica
        if self.elegida is not None:
            self.enviar_ruta(b"S", self.elegida)
        else:
            self.enviar_ruta(b"P", self.rutas.local)
            self.enviar_ruta(b"P", self.rutas.publica)

    def datagram_received(self, datos, direccion):
        origen_conocido = (direccion in (self.rutas.publica, self.rutas.local)
                           if self.rutas else direccion == self.rival)
        if not origen_conocido:
            return
        firma, mensaje = datos[:32], datos[32:]
        if (not mensaje.startswith(self.cabecera_rival)
                or not hmac.compare_digest(firma, hmac.digest(self.clave, mensaje, "sha256"))):
            return
        carga = mensaje[len(self.cabecera_rival):]
        if self.rutas and len(carga) == 3 and carga[:2] == b"R" + self.puesto:
            self.tramitar_ruta(carga[2:], direccion)
            return
        if direccion != self.rival:
            return
        if carga.startswith(b"N") and len(carga) <= 161 and self.listo.is_set():
            nombre = carga[1:].decode("utf-8", errors="replace").strip()
            if nombre.isprintable() and len(nombre) <= 40:
                self.nombre_rival = nombre
        elif carga == b"H":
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
        proximo_ping = inicio
        while not cancelado():
            ahora = self.bucle.time()
            if ahora - self.ultimo >= SILENCIO_MAXIMO:
                raise OSError("El rival dejó de responder por UDP directo.")
            if not self.listo.is_set() and ahora - inicio >= SILENCIO_MAXIMO:
                raise OSError("No se completó QUIC. Usen la misma versión de Descubrir.")
            if self.terminado.is_set():
                raise OSError("Se cerró el enlace QUIC directo.")
            if self.rival is None:
                self.sondear_rutas(ahora)
            else:
                self.enviar(b"H")
            if ahora >= proximo_ping and self.listo.is_set():
                self.sonda_ping += 1
                self.envio_ping = ahora
                self.quic._quic.send_ping(self.sonda_ping)
                self.quic.transmit()
                if self.nombre:
                    self.enviar(b"N", self.nombre.encode("utf-8"))
                self.informar("ping", "Ping · " + self.resumen_ping())
                proximo_ping = ahora + 3
            if ahora >= proximo_estado and self.listo.is_set():
                self.informar("detalle",
                              f"UDP juego → rival: {self.enviados} | rival → juego: {self.recibidos}"
                              f" | descartados: {self.descartados} | conexiones TCP: {self.tcp}")
                proximo_estado = ahora + 10
            await asyncio.sleep(1 if self.listo.is_set() else 0.25)

    async def cerrar(self):
        self.listo.clear()
        activos = list(self.flujos)
        for tarea in activos:
            tarea.cancel()
        await asyncio.gather(*activos, return_exceptions=True)
        if not self.cliente or self.sonda.is_set():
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
                      informar, cancelado, nombre=""):
    bucle = asyncio.get_running_loop()
    sala = RedSala(rival, ("127.0.0.1", puerto_juego), jugador, codigo, informar, nombre=nombre)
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
    def __init__(self, servidor, recibir):
        self.servidor = servidor
        self.recibir = recibir
        self.enlaces = {}

    def datagram_received(self, datos, direccion):
        if direccion == self.servidor:
            self.recibir(datos)
            return
        enlace = self.enlaces.get(datos[32:32 + len(PREFIJO) + 1])
        if enlace:
            enlace.datagram_received(datos, direccion)


class ProxyGrupo(asyncio.DatagramProtocol):
    def __init__(self):
        self.enlace = None

    def datagram_received(self, datos, direccion):
        if self.enlace:
            self.enlace.udp_del_juego(datos, direccion)

    def conexion(self, lector, escritor):
        if self.enlace:
            self.enlace.conexion_local(lector, escritor)
        else:
            escritor.close()


async def transportar_grupo(red, rivales, proxies, puerto_juego, puesto, codigo, *,
                            servidor, consulta, informar, cancelado, nombre=""):
    bucle = asyncio.get_running_loop()
    red.setblocking(False)
    juego = "127.0.0.1", puerto_juego
    total = len(proxies) + 1
    activos = {}
    locales = {}

    def recibir(datos):
        nonlocal rivales
        try:
            miembros = leer_miembros(datos.decode("ascii"), codigo, total)
        except (ValueError, UnicodeError):
            return
        if miembros and miembros[0] == puesto:
            rivales = miembros[1]

    def detalle(tipo, texto):
        if tipo == "detalle":
            informar(tipo, texto)

    def filtrar_evento(tipo, texto):
        if tipo == "detalle" and not texto.startswith("UDP juego"):
            detalle(tipo, texto)

    async def quitar(p):
        _, enlace, tarea = activos.pop(p)
        locales[p][0].enlace = None
        compartida.enlaces.pop(enlace.cabecera_rival)
        tarea.cancel()
        await asyncio.gather(tarea, return_exceptions=True)
        await enlace.cerrar()

    async with AsyncExitStack() as recursos:
        for p, (udp, tcp) in proxies.items():
            udp.setblocking(False)
            tcp.setblocking(False)
            proxy = ProxyGrupo()
            escucha = await asyncio.start_server(proxy.conexion, sock=tcp)
            await recursos.enter_async_context(escucha)
            canal, _ = await bucle.create_datagram_endpoint(lambda: proxy, sock=udp)
            recursos.callback(canal.close)
            locales[p] = proxy, canal

        compartida = RedCompartida(servidor, recibir)
        transporte, _ = await bucle.create_datagram_endpoint(lambda: compartida, sock=red)
        recursos.callback(transporte.close)
        siguiente = 0
        anterior = None
        siguiente_estado = 0
        ocupacion = None
        listo = False
        try:
            while not cancelado():
                if bucle.time() >= siguiente:
                    transporte.sendto(consulta, servidor)
                    siguiente = bucle.time() + 1
                for p, (direccion, enlace, tarea) in list(activos.items()):
                    if tarea.done() or rivales.get(p) != direccion:
                        if tarea.done() and not tarea.cancelled() and tarea.exception():
                            detalle("detalle", f"Jugador {p}: {tarea.exception()}")
                        await quitar(p)
                for p, direccion in rivales.items():
                    if p in activos:
                        continue
                    enlace = RedSala(direccion, juego, puesto, codigo, filtrar_evento, puesto_rival=p, nombre=nombre)
                    proxy, enlace.udp_local = locales[p]
                    proxy.enlace = enlace
                    compartida.enlaces[enlace.cabecera_rival] = enlace
                    enlace.connection_made(transporte)
                    activos[p] = direccion, enlace, asyncio.create_task(enlace.mantener(cancelado))
                cantidad = len(rivales) + 1
                if cantidad != ocupacion:
                    ocupacion = cantidad
                    informar("ocupacion", cantidad)
                    if cantidad == 1 and not listo:
                        informar("esperando", f"Esperando al segundo jugador (1/{total})…")
                rutas = tuple(e.resumen_ruta() for _, e, _ in activos.values() if e.listo.is_set())
                if rutas and not listo and len(rutas) == len(rivales):
                    listo = True
                    informar("listo", "Enlaces directos listos. Abre SSSS.")
                if rutas != anterior:
                    informar("rutas", " · ".join(rutas))
                    anterior = rutas
                if bucle.time() >= siguiente_estado:
                    pings = [e.resumen_ping() for _, (_, e, _) in sorted(activos.items())
                             if e.listo.is_set()]
                    informar("ping", "Ping · " + " | ".join(pings))
                    contadores = [
                        f"{p}: enviados {e.enviados}, recibidos {e.recibidos}, descartados {e.descartados}"
                        for p, (_, e, _) in sorted(activos.items()) if e.listo.is_set()
                    ]
                    informar("detalle", "UDP por jugador · " + " | ".join(contadores))
                    siguiente_estado = bucle.time() + 3
                await asyncio.sleep(0.15)
        finally:
            transporte.sendto(f"S {codigo} X {total}".encode(), servidor)
            for p in list(activos):
                await quitar(p)
