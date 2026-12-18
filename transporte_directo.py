"""Reenvío local de SSSS sobre el socket UDP abierto entre los jugadores."""

import asyncio
from contextlib import AsyncExitStack, suppress
import hmac
from struct import Struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from prueba_udp_directa import RutaRival, leer_miembros

PREFIJO = b"SSSS-DIRECTO3"
SILENCIO_MAXIMO = 30
MAX_CONEXIONES = 16
ESPERA_RUTA_LOCAL = 1.25
TAM_BLOQUE = 1024
VENTANA = 16
TRAMA = Struct("!cII")  # operación, conexión, número de bloque


class Flujo:
    """Puente TCP bidireccional con ventana acotada y acuses acumulativos."""

    def __init__(self, sala, numero):
        self.sala = sala
        self.numero = numero
        self.pendientes = {}
        self.recibidos = {}
        self.siguiente = self.esperado = 0
        self.credito = asyncio.Event()
        self.datos = asyncio.Event()
        self.fallo = False
        self.cambio = asyncio.Event()
        self.credito.set()

    def emitir(self, op, secuencia, datos=b""):
        self.sala.proteger(TRAMA.pack(op, self.numero, secuencia) + datos)

    def recibir(self, op, secuencia, datos):
        if op == b"X":
            self.fallo = True
            self.cambio.set()
        elif op == b"A":
            if secuencia <= self.siguiente:
                for n in list(self.pendientes):
                    if n < secuencia:
                        del self.pendientes[n]
                        self.cambio.set()
                if len(self.pendientes) < VENTANA:
                    self.credito.set()
        elif op in (b"O", b"B", b"F"):
            if secuencia < self.esperado:
                self.emitir(b"A", self.esperado)
            elif secuencia < self.esperado + VENTANA:
                self.recibidos.setdefault(secuencia, (op, datos))
                self.datos.set()

    def poner(self, op, datos=b""):
        ahora = self.sala.bucle.time()
        self.pendientes[self.siguiente] = (op, datos, ahora)
        self.cambio.set()
        self.emitir(op, self.siguiente, datos)
        self.siguiente += 1
        if len(self.pendientes) >= VENTANA:
            self.credito.clear()

    async def enviar(self, lector):
        while True:
            await self.credito.wait()
            bloque = await lector.read(TAM_BLOQUE)
            if not bloque:
                self.poner(b"F")
                break
            self.poner(b"B", bloque)
        while self.pendientes:
            self.credito.clear()
            await self.credito.wait()

    async def entregar(self, escritor):
        while True:
            while self.esperado not in self.recibidos:
                self.datos.clear()
                await self.datos.wait()
            op, bloque = self.recibidos[self.esperado]
            if op == b"B":
                escritor.write(bloque)
                await escritor.drain()
            elif op == b"F":
                escritor.write_eof()
            elif self.esperado != 0:
                raise ConnectionError("Apertura TCP fuera de orden.")
            del self.recibidos[self.esperado]
            self.esperado += 1
            self.emitir(b"A", self.esperado)
            if op == b"F":
                return

    async def vigilar(self):
        # Repetir solo el primer hueco. Los bloques posteriores pueden estar en cola.
        ultimo = None
        intentos = 0
        while not self.fallo:
            self.cambio.clear()
            espera = None
            if self.pendientes:
                n = next(iter(self.pendientes))
                op, datos, inicio = self.pendientes[n]
                if n != ultimo:
                    ultimo, intentos, enviado = n, 0, inicio
                ahora = self.sala.bucle.time()
                if ahora - inicio > SILENCIO_MAXIMO:
                    raise TimeoutError("Sin acuse TCP del rival.")
                base = max(.15, (self.sala.ping_ms or 100) * .002)
                if ahora - enviado >= min(2, base * 2 ** min(intentos, 4)):
                    self.emitir(op, n, datos)
                    enviado = ahora
                    intentos += 1
                espera = max(.01, enviado + min(2, base * 2 ** min(intentos, 4)) - ahora)
            try:
                await asyncio.wait_for(self.cambio.wait(), espera)
            except asyncio.TimeoutError:
                pass
        raise ConnectionResetError("El rival cerró el flujo.")

    async def ejecutar(self, lector, escritor):
        tareas = []
        try:
            if lector is None:
                lector, escritor = await asyncio.wait_for(asyncio.open_connection(*self.sala.juego), 5)
            else:
                self.poner(b"O")
                self.credito.clear()  # No enviar datos hasta que se abra el TCP remoto.
            self.sala.tcp += 1
            if self.sala.tcp == 1:
                self.sala.informar("detalle", "Primera conexión TCP de SSSS en reenvío directo.")
            tareas = [asyncio.create_task(c) for c in
                      (self.enviar(lector), self.entregar(escritor), self.vigilar())]
            puente = asyncio.gather(*tareas[:2])
            try:
                terminadas, _ = await asyncio.wait((puente, tareas[2]), return_when=asyncio.FIRST_COMPLETED)
                for tarea in terminadas:
                    tarea.result()
            finally:
                puente.cancel()
                await asyncio.gather(puente, return_exceptions=True)
            self.sala.cerrados[self.numero] = self.esperado
        except (OSError, asyncio.TimeoutError) as error:
            self.sala.informar("detalle", f"Conexión TCP de SSSS cerrada: {error}")
            self.sala.cerrados[self.numero] = 0
            if not self.fallo:
                self.emitir(b"X", 0)
        finally:
            self.sala.canales.pop(self.numero, None)
            for tarea in tareas:
                tarea.cancel()
            if escritor is not None:
                escritor.close()
            await asyncio.gather(*tareas, return_exceptions=True)
            if escritor is not None:
                with suppress(OSError):
                    await escritor.wait_closed()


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
        self.privada = X25519PrivateKey.generate()
        self.publica = self.privada.public_key().public_bytes_raw()
        self.remota = None
        self.contador = 0
        self.proximo = 1 if self.cliente else 2
        self.canales = {}
        self.cerrados = {}
        self.bucle = asyncio.get_running_loop()
        self.ultimo = self.bucle.time()
        self.listo = asyncio.Event()
        self.red = None
        self.udp_local = None
        self.sonda_ping = 0
        self.envio_ping = self.medicion_ping = 0
        self.ping_ms = None
        self.enviados = self.recibidos = self.descartados = self.tcp = 0
        self.flujos = set()

    def connection_made(self, transporte):
        self.red = transporte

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
        elif carga.startswith(b"H") and len(carga) == 33:
            self.negociar(carga[1:])
        elif carga.startswith(b"T"):
            self.procesar(carga[1:])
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

    def negociar(self, publica):
        if self.remota is not None:
            return
        try:
            secreto = self.privada.exchange(X25519PublicKey.from_public_bytes(publica))
        except ValueError:
            return
        self.remota = publica

        # Claves independientes para cada sentido y cada pareja de jugadores.
        def canal(origen, destino):
            clave = HKDF(algorithm=hashes.SHA256(), length=32, salt=self.clave,
                         info=origen + destino).derive(secreto)
            return ChaCha20Poly1305(clave)

        self.salida = canal(self.cabecera, self.cabecera_rival)
        self.entrada = canal(self.cabecera_rival, self.cabecera)
        self.enviar(b"H", self.publica)
        self.proteger(b"P" + bytes(8))

    def proteger(self, datos):
        self.contador += 1
        nonce = self.contador.to_bytes(12, "big")
        self.enviar(b"T", nonce + self.salida.encrypt(nonce, datos, self.cabecera))

    def procesar(self, paquete):
        if self.remota is None or not 29 <= len(paquete) <= 28 + TRAMA.size + TAM_BLOQUE:
            return
        try:
            datos = self.entrada.decrypt(paquete[:12], paquete[12:], self.cabecera_rival)
        except InvalidTag:
            return
        self.ultimo = self.bucle.time()
        if not self.listo.is_set():
            self.listo.set()
            self.informar("listo", "Enlace directo listo. Abre SSSS para probar UDP y TCP.")
            self.informar("rutas", self.resumen_ruta())
        if datos[:1] == b"P" and len(datos) == 9:
            self.proteger(b"E" + datos[1:])
        elif datos[:1] == b"E" and len(datos) == 9:
            if self.sonda_ping and int.from_bytes(datos[1:], "big") == self.sonda_ping:
                self.ping_ms = (self.ultimo - self.envio_ping) * 1000
                self.medicion_ping = self.ultimo
        elif len(datos) >= TRAMA.size:
            op, numero, secuencia = TRAMA.unpack_from(datos)
            if numero in self.cerrados:
                fin = self.cerrados[numero]
                if op in (b"O", b"B", b"F"):
                    self.proteger(TRAMA.pack(b"A" if fin else b"X", numero, fin))
                return
            if numero not in self.canales:
                if op != b"O" or secuencia or numero % 2 == self.proximo % 2:
                    return
                if len(self.canales) >= MAX_CONEXIONES:
                    self.proteger(TRAMA.pack(b"X", numero, 0))
                    return
                self.abrir(numero, None, None)
            self.canales[numero].recibir(op, secuencia, datos[TRAMA.size:])

    def conexion_local(self, lector, escritor):
        if not self.listo.is_set() or len(self.canales) >= MAX_CONEXIONES:
            escritor.close()
            return
        numero = self.proximo
        self.proximo += 2
        self.abrir(numero, lector, escritor)

    def abrir(self, numero, lector, escritor):
        flujo = self.canales[numero] = Flujo(self, numero)
        tarea = asyncio.create_task(flujo.ejecutar(lector, escritor))
        self.flujos.add(tarea)
        tarea.add_done_callback(self.flujos.discard)

    async def mantener(self, cancelado):
        inicio = self.bucle.time()
        proximo_estado = inicio + 10
        proximo_ping = inicio
        while not cancelado():
            ahora = self.bucle.time()
            if ahora - self.ultimo >= SILENCIO_MAXIMO:
                raise OSError("El rival dejó de responder por UDP directo.")
            if not self.listo.is_set() and ahora - inicio >= SILENCIO_MAXIMO:
                raise OSError("No se completó el enlace P2P. Usen la misma versión de Descubrir.")
            if self.rival is None:
                self.sondear_rutas(ahora)
            elif not self.listo.is_set():
                self.enviar(b"H", self.publica)
                if self.remota is not None:
                    self.proteger(b"P" + bytes(8))
            if ahora >= proximo_ping and self.listo.is_set():
                self.sonda_ping += 1
                self.envio_ping = ahora
                self.proteger(b"P" + self.sonda_ping.to_bytes(8, "big"))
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
