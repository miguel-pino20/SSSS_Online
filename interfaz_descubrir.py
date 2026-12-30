"""Interfaz de escritorio para las salas directas de SSSS."""

import json
from pathlib import Path
from queue import Empty, Queue, SimpleQueue
from threading import Event, Thread
import secrets
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from actualizador import VERSION
from comentarista import reproducir
from editor_voz import abrir_editor, abrir_catalogo
from narracion import MODOS, narrar
from tema_ssss import aplicar_tema
from auxiliar_ssss import INSTALACION_LINUX, RUTA_GUARDADA, localizar_juego
from instalacion_online import (
    activar_personajes, preparar_instalacion, respaldos_sala, restaurar_sala_al_abrir,
)
from inicio_juego import ErrorCierreJuego, LINUX, abrir_juego, instalaciones_linux
from partida_base import destino_partida, instalar_partida
from descubrimiento_sin_vpn import ejecutar_lan, ejecutar_sala
from discord_cliente import (
    archivo_sesion, descargar_avatar, guardar_sesion, mantener_directorio, recuperar_sesion,
    vincular_discord,
)
from perfil_discord import url_api_configurada
from prueba_udp_directa import CODIGO_SALA

PESTANAS = ("crear", "unirse", "configuracion", "ayuda")


def preferencias_locales():
    return archivo_sesion().with_name("configuracion.json")


def leer_preferencias():
    try:
        datos = json.loads(preferencias_locales().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return datos if isinstance(datos, dict) else {}


def ruta_inicial():
    if (Path.cwd() / "SSSS.exe").is_file():
        return str(Path.cwd())
    try:
        guardada = RUTA_GUARDADA.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        guardada = ""
    return guardada or (str(INSTALACION_LINUX) if INSTALACION_LINUX.is_dir() else "")


class Ventana:
    def __init__(self, raiz, estado_actualizacion=""):
        self.raiz = raiz
        self.eventos = SimpleQueue()
        self.comandos = Queue()
        self.cancelacion = Event()
        self.aviso_juego = tk.StringVar()
        self.activa = False
        self.desconectando_discord = False
        self.vinculando = False
        self.ruta_preparada = None
        self.revision_ruta = None
        self.instalando_partida = False
        self.entrando = False
        self.cerrando = False
        self.perfil = None
        self.salas = {}
        self.anuncio_sala = None
        self.sala_invitada = None
        self.sala_heredada = None
        self.imagen_avatar = None
        self.intento_sesion = False
        preferencias = leer_preferencias()
        self.lanzador = preferencias.get("lanzador", "")
        if not isinstance(self.lanzador, str):
            self.lanzador = ""
        es_lan = preferencias.get("modo") == "lan"
        self.modo = tk.StringVar(value="lan" if es_lan else "online")
        try:
            self.api = url_api_configurada()
            mensaje_api = "" if self.api else "Falta configurar la URL HTTPS de SSSS Online."
        except (OSError, ValueError) as error:
            self.api = ""
            mensaje_api = str(error)
        self.ruta = tk.StringVar(value=ruta_inicial())
        self.codigo = tk.StringVar()
        self.codigo_creado = tk.StringVar()
        self.codigo_activo = ""
        self.vista = "configuracion" if es_lan else "crear"
        self.transicion = None
        self.estado = tk.StringVar(value="Sin conexión")
        self.aviso = tk.StringVar(value="Prepara SSSS para buscar salas en tu red local."
                                 if es_lan else mensaje_api or "Vincula Discord para usar tu perfil de SSSS.")
        self.identidad = tk.StringVar(value="Discord sin vincular")
        self.detalle = tk.StringVar()
        self.ping_jugadores = tk.StringVar()
        self.rutas_conexion = tk.StringVar()
        self.publicar_sala = tk.BooleanVar(value=True)
        self.capacidad = tk.StringVar(value="4")
        self.estado_salas = tk.StringVar(value="Vincula Discord para ver las salas disponibles.")

        titulo = f"SSSS Online {VERSION}"
        if estado_actualizacion:
            titulo += f" · {estado_actualizacion}"
        raiz.title(titulo)
        icono = Path(__file__).resolve().parent / "recursos" / "ssss-online.png"
        raiz.iconphoto(True, tk.PhotoImage(master=raiz, file=str(icono)))
        raiz.minsize(595, 635)
        raiz.protocol("WM_DELETE_WINDOW", self.cerrar)
        aplicar_tema(raiz)

        panel = ttk.Frame(raiz, padding=24)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(5, weight=1)
        ttk.Label(panel, text="Salas directas de SSSS", style="Titulo.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 20))

        cuenta = ttk.Frame(panel)
        cuenta.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        self.avatar = ttk.Label(cuenta)
        self.avatar.pack(side="left")
        ttk.Label(cuenta, textvariable=self.identidad, wraplength=355).pack(side="left")
        self.discord = ttk.Button(cuenta, text="Vincular Discord", command=self.cambiar_sesion_discord)
        self.discord.pack(side="right", padx=(8, 0))

        ttk.Label(panel, text="Carpeta de SSSS").grid(row=2, column=0, sticky="w")
        self.campo_ruta, self.buscar = self.campo_con_boton(
            panel, 3, self.ruta, "Examinar…", self.elegir_carpeta)

        navegacion = ttk.Frame(panel)
        navegacion.grid(row=4, column=0, sticky="ew", pady=(16, 0))
        self.pestanas = {}
        for columna, (ident, titulo) in enumerate(zip(PESTANAS, ("Crear", "Unirse", "Configuración", "Ayuda"))):
            navegacion.columnconfigure(columna, weight=1, uniform="secciones")
            boton = ttk.Button(navegacion, text=titulo,
                               command=lambda vista=ident: self.mostrar_vista(vista))
            boton.grid(row=0, column=columna, sticky="ew", padx=(0, 3) if columna == 0 else (3, 0))
            self.pestanas[ident] = boton

        self.contenedor = ttk.Frame(panel)
        self.contenedor.grid(row=5, column=0, sticky="nsew", pady=(12, 8))
        self.vistas = {"crear": self.vista_crear(self.contenedor),
                       "unirse": self.vista_unirse(self.contenedor),
                       "configuracion": self.vista_configuracion(self.contenedor),
                       "ayuda": self.vista_ayuda(self.contenedor)}
        self.actualizar_pestanas()
        self.vistas[self.vista].place(relwidth=1, relheight=1)
        raiz.update_idletasks()
        self.contenedor.configure(height=max(v.winfo_reqheight() for v in self.vistas.values()))

        ttk.Separator(panel).grid(row=6, column=0, sticky="ew")
        estado = ttk.Frame(panel, padding=(0, 12, 0, 0))
        estado.grid(row=7, column=0, sticky="ew")
        encabezado = ttk.Frame(estado)
        encabezado.pack(fill="x")
        ttk.Label(encabezado, textvariable=self.estado, style="Estado.TLabel").pack(side="left")
        self.detener = ttk.Button(encabezado, text="Finalizar sesión", command=self.cancelar)
        self.detener.pack(side="right")
        self.enlace_discord = None
        self.copiar_discord = ttk.Button(
            encabezado, text="Copiar enlace de Discord", command=self.copiar_enlace_discord,
        )
        self.etiqueta_juego = ttk.Label(estado, textvariable=self.aviso_juego, wraplength=505)
        self.etiqueta_aviso = ttk.Label(estado, textvariable=self.aviso, wraplength=505)
        self.etiqueta_aviso.pack(anchor="w", pady=(4, 0))
        ttk.Label(estado, textvariable=self.rutas_conexion, style="Detalle.TLabel",
                  wraplength=505).pack(anchor="w", pady=(5, 0))
        ttk.Label(estado, textvariable=self.ping_jugadores, style="Detalle.TLabel",
                  wraplength=505).pack(anchor="w", pady=(5, 0))
        ttk.Label(estado, textvariable=self.detalle, style="Detalle.TLabel",
                  wraplength=505).pack(anchor="w", pady=(5, 0))

        self.controles()
        self.ruta.trace_add("write", self.programar_configuracion)
        self.campo_ruta.bind("<Return>", lambda _: self.programar_configuracion())
        self.programar_configuracion()
        raiz.after(75, self.leer_eventos)
        if self.api and not es_lan:
            self.vincular(automatico=True)

    def vista_crear(self, padre):
        vista = ttk.Frame(padre, padding=(0, 4))
        vista.columnconfigure(0, weight=1)
        opciones = ttk.Frame(vista)
        opciones.grid(row=0, column=0, sticky="ew")
        ttk.Label(opciones, text="Jugadores").pack(side="left")
        self.elegir_capacidad = ttk.Combobox(
            opciones, values=("2", "3", "4"), textvariable=self.capacidad, width=4, state="readonly")
        self.elegir_capacidad.pack(side="left", padx=(8, 0))
        self.publicar = ttk.Checkbutton(opciones, text="Mostrar mi sala en el listado",
                                        variable=self.publicar_sala)
        self.publicar.pack(side="left", padx=(16, 0))
        self.crear = ttk.Button(vista, text="Crear sala", style="Principal.TButton",
                                command=lambda: self.iniciar("A"))
        self.crear.grid(row=1, column=0, sticky="w", pady=(12, 0))

        self.invitacion = ttk.Frame(vista)
        self.invitacion.columnconfigure(0, weight=1)
        self.invitacion.grid(row=2, column=0, sticky="ew", pady=(16, 0))
        ttk.Label(self.invitacion, text="Código para invitar").grid(row=0, column=0, sticky="w")
        campo, self.copiar = self.campo_con_boton(
            self.invitacion, 1, self.codigo_creado, "Copiar código", self.copiar_codigo)
        campo.state(["readonly"])
        self.invitacion.grid_remove()
        return vista

    def vista_unirse(self, padre):
        vista = ttk.Frame(padre, padding=(0, 4))
        vista.columnconfigure(0, weight=1)
        ttk.Label(vista, text="Código de sala").grid(row=0, column=0, sticky="w")
        self.campo_codigo, self.unirse = self.campo_con_boton(
            vista, 1, self.codigo, "Unirse con código", lambda: self.iniciar("B"))
        self.campo_codigo.bind("<Return>", lambda evento: self.unirse.invoke())

        listado = ttk.Frame(vista)
        listado.grid(row=2, column=0, sticky="ew", pady=(13, 0))
        ttk.Label(listado, text="Salas disponibles", style="Estado.TLabel").pack(anchor="w")
        filas = ttk.Frame(listado)
        filas.pack(fill="x", pady=(5, 0))
        self.tabla = ttk.Treeview(filas, columns=("anfitrion", "jugadores"),
                                  show="headings", height=4, selectmode="browse")
        self.tabla.heading("anfitrion", text="Anfitrión")
        self.tabla.heading("jugadores", text="Jugadores")
        self.tabla.column("anfitrion", width=380)
        self.tabla.column("jugadores", width=95, stretch=False, anchor="center")
        barra = ttk.Scrollbar(filas, orient="vertical", command=self.tabla.yview)
        self.tabla.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        self.tabla.pack(side="left", fill="x", expand=True)
        self.tabla.bind("<<TreeviewSelect>>", lambda evento: self.controles())
        self.tabla.bind("<Double-1>", self.entrar_doble_clic)
        self.tabla.bind("<Return>", lambda evento: self.entrar_sala())

        opciones = ttk.Frame(listado)
        opciones.pack(fill="x", pady=(7, 0))
        self.entrar = ttk.Button(opciones, text="Entrar a la sala", command=self.entrar_sala)
        self.entrar.pack(side="right")
        ttk.Label(opciones, textvariable=self.estado_salas, style="Detalle.TLabel",
                  wraplength=365).pack(side="left")
        return vista

    def cambiar_narracion(self):
        if self.parar_voz is not None:
            self.parar_voz.set()
            self.boton_auto.state(["disabled"])
            return
        ruta = self.ruta.get().strip()
        if not ruta:
            messagebox.showerror("Comentarista", "Selecciona la carpeta del juego.")
            return
        modo = self.modo_voz.get()
        self.modo_voz.state(["disabled"])
        detener = self.parar_voz = Event()
        self.boton_auto.configure(text="Detener narración")
        self.boton_voz.state(["disabled"])

        def terminar(error):
            self.parar_voz = None
            self.modo_voz.state(["!disabled"])
            self.boton_auto.configure(text="Activar narración")
            self.boton_auto.state(["!disabled"])
            self.boton_voz.state(["!disabled"])
            self.estado_voz.set("Detenida")
            if error:
                messagebox.showerror("Comentarista", error, parent=self.raiz)

        def ejecutar():
            error = ""
            try:
                carpeta = localizar_juego(ruta, requiere_settings=False)
                narrar(carpeta, detener, lambda t: self.raiz.after(0, self.estado_voz.set, t), modo)
            except Exception as exc:
                error = str(exc)
            finally:
                if not self.cerrando:
                    self.raiz.after(0, terminar, error)

        Thread(target=ejecutar, daemon=True).start()

    def probar_comentarista(self):
        ruta = self.ruta.get().strip()
        if LINUX:
            self.boton_auto.state(["disabled"])
        self.boton_voz.configure(state="disabled", text="Reproduciendo…")

        def escuchar():
            try:
                juego = localizar_juego(ruta, requiere_settings=False)
                reproducir(juego, secrets.choice((2, 3, 4, 7, 83)))
            except Exception as error:
                self.raiz.after(0, messagebox.showerror, "Comentarista", str(error))
            finally:
                if LINUX:
                    self.raiz.after(0, self.boton_auto.state, ["!disabled"])
                self.raiz.after(0, lambda: self.boton_voz.configure(
                    state="normal", text="Probar comentarista"))

        Thread(target=escuchar, daemon=True).start()

    def vista_configuracion(self, padre):
        vista = ttk.Frame(padre, padding=(0, 4))
        vista.columnconfigure(0, weight=1)
        ttk.Label(vista, text="Modo de juego", style="Estado.TLabel").grid(row=0, column=0, sticky="w")
        modos = ttk.Frame(vista)
        modos.grid(row=1, column=0, sticky="ew", pady=(7, 12))
        self.radios_modo = []
        for valor, nombre in (("online", "SSSS Online"), ("lan", "Red local")):
            radio = ttk.Radiobutton(modos, text=nombre, value=valor, variable=self.modo,
                                    command=self.cambiar_modo)
            radio.pack(side="left", padx=(0, 18))
            self.radios_modo.append(radio)

        self.parar_voz = None
        self.estado_voz = tk.StringVar(value="Lee las barras de vida de SSSS (16:9)")
        if LINUX:
            audio = ttk.Frame(vista)
            audio.grid(row=8, column=0, sticky="ew", pady=(8, 0))
            self.boton_auto = ttk.Button(audio, text="Activar narración", command=self.cambiar_narracion)
            self.boton_auto.pack(side="left")
            self.modo_voz = ttk.Combobox(audio, state="readonly", values=MODOS, width=13)
            self.modo_voz.current(0)
            self.modo_voz.pack(side="left", padx=6)
            ttk.Label(audio, textvariable=self.estado_voz, wraplength=205).pack(side="left")
            self.raiz.bind("<Destroy>", lambda e: self.parar_voz.set()
                           if e.widget == self.raiz and self.parar_voz else None, add="+")
        self.boton_voz = ttk.Button(modos, text="Probar comentarista", command=self.probar_comentarista)
        self.boton_voz.pack(side="left")

        self.ayuda_online = ttk.Label(vista, text="Vincula Discord y usa Crear o Unirse para jugar por Internet.",
                                      wraplength=505)
        self.ayuda_online.grid(row=2, column=0, sticky="w")
        self.opciones_lan = ttk.Frame(vista)
        self.opciones_lan.columnconfigure(0, weight=1)
        self.opciones_lan.grid(row=2, column=0, sticky="ew")
        ttk.Label(self.opciones_lan,
                  text="Conecta ambas PCs a la misma red y prepara el juego con SSSS cerrado. La búsqueda de salas se hace automáticamente dentro del juego.",
                  wraplength=505).grid(row=0, column=0, sticky="w")
        self.activar_lan = ttk.Button(self.opciones_lan, text="Preparar red local",
                                      style="Principal.TButton", command=self.iniciar_lan)
        self.activar_lan.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.boton_partida = ttk.Button(vista, text="Descargar e instalar partida base",
                                        command=self.instalar_guardado)
        self.boton_partida.grid(row=3, column=0, sticky="w", pady=(14, 0))
        self.boton_monedas = ttk.Button(vista, text="Aplicar 99.999.999 monedas",
                                        command=lambda: self.instalar_guardado(solo_monedas=True))
        self.boton_monedas.grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.boton_restaurar = ttk.Button(vista, text="Restaurar configuración de sala",
                                         command=self.restaurar_sala)
        self.boton_restaurar.grid(row=5, column=0, sticky="w", pady=(8, 0))
        if LINUX:
            ttk.Button(vista, text="Catálogo de voces…", command=lambda: abrir_catalogo(self.raiz)).grid(
                row=4, column=0, sticky="e", pady=(8, 0))
            ttk.Button(vista, text="Texto a voz…", command=lambda: abrir_editor(self.raiz)).grid(
                row=5, column=0, sticky="e", pady=(8, 0))
            ttk.Label(vista, text="Wine o Proton").grid(row=6, column=0, sticky="w", pady=(12, 4))
            fila = ttk.Frame(vista)
            fila.grid(row=7, column=0, sticky="ew")
            self.selector_lanzador = ttk.Combobox(fila, state="readonly")
            self.selector_lanzador.pack(side="left", fill="x", expand=True)
            self.selector_lanzador.bind("<<ComboboxSelected>>", self.seleccionar_lanzador)
            self.boton_lanzador = ttk.Button(fila, text="Examinar…", command=self.buscar_lanzador)
            self.boton_lanzador.pack(side="right", padx=(8, 0))
            self.actualizar_lanzadores()
        self.mostrar_modo()
        return vista

    def actualizar_lanzadores(self):
        self.lanzadores = instalaciones_linux()
        if not self.lanzador:
            self.lanzador = next(iter(self.lanzadores.values()), "")
        if self.lanzador and self.lanzador not in self.lanzadores.values():
            etiqueta = f"Personalizado · {self.lanzador}"
            self.lanzadores[etiqueta] = self.lanzador
        self.selector_lanzador.configure(values=tuple(self.lanzadores))
        self.selector_lanzador.set(next((nombre for nombre, ruta in self.lanzadores.items()
                                          if ruta == self.lanzador), ""))

    def seleccionar_lanzador(self, _):
        self.lanzador = self.lanzadores[self.selector_lanzador.get()]
        self.guardar_preferencias()

    def buscar_lanzador(self):
        ruta = filedialog.askopenfilename(parent=self.raiz, title="Selecciona el ejecutable wine o proton")
        if ruta:
            self.lanzador = ruta
            self.actualizar_lanzadores()
            self.guardar_preferencias()

    def vista_ayuda(self, padre):
        temas = {
            "Configurar el juego": (
                "Cierra SSSS y pulsa Examinar. Selecciona la carpeta que contiene SSSS.exe.",
                "Espera el mensaje «Configuración del juego lista» y vincula Discord. En Linux, elige Wine o Proton en Configuración.",
                "Si quieres aplicar la partida base, usa el botón en Configuración con el juego cerrado.",
            ),
            "Crear una sala": (
                "Con el juego cerrado, entra en Crear, elige la capacidad y pulsa Crear sala.",
                "Comparte el código o deja marcada la opción para mostrar la sala en el listado.",
                "SSSS se abrirá automáticamente. Cuando aparezca «Enlace directo listo», crea la partida en Batalla de jugador.",
            ),
            "Unirse a una sala": (
                "Con el juego cerrado, entra en Unirse. Selecciona una sala del listado o pega su código.",
                "Pulsa Entrar a la sala o Unirse con código, según corresponda.",
                "SSSS se abrirá automáticamente. Cuando aparezca «Enlace directo listo», busca la partida en Batalla de jugador.",
            ),
            "Recuperar una configuración bloqueada": (
                "Si el auxiliar tiene una sesión activa, pulsa Finalizar sesión para cerrar SSSS.",
                "Cierra las otras instancias de SSSS Online y vuelve a abrir el auxiliar para que intente recuperar la configuración.",
                "Si sigue bloqueada, ve a Configuración, pulsa Restaurar configuración de sala y confirma. Espera «Configuración del juego lista».",
            ),
        }
        vista = ttk.Frame(padre, padding=(0, 4))
        vista.columnconfigure(0, weight=1)
        ttk.Label(vista, text="Guía de SSSS Online", style="Estado.TLabel").grid(sticky="w")
        selector = ttk.Combobox(vista, values=tuple(temas), state="readonly", width=41)
        selector.grid(sticky="ew", pady=(8, 12))
        pasos = ttk.Label(vista, justify="left", wraplength=500)
        pasos.grid(sticky="nw")

        def mostrar(_=None):
            pasos.configure(text="\n\n".join(
                f"{numero}. {paso}" for numero, paso in enumerate(temas[selector.get()], 1)
            ))

        selector.bind("<<ComboboxSelected>>", mostrar)
        selector.current(0)
        mostrar()
        comunidad = ttk.Frame(vista)
        comunidad.grid(sticky="w", pady=(14, 0))
        ttk.Button(comunidad, text="Servidor de Discord",
                   command=lambda: webbrowser.open("https://discord.gg/4NEbFUR8fR")).pack(side="left")
        ttk.Button(comunidad, text="Comunidad de WhatsApp",
                   command=lambda: webbrowser.open(
                       "https://chat.whatsapp.com/FoJYu2Ai5GUAIQuMvEY704")).pack(side="left", padx=(8, 0))
        return vista

    def restaurar_sala(self):
        try:
            ruta = self.ruta.get().strip()
            if not ruta:
                raise ValueError("Selecciona primero la carpeta del juego.")
            juego = localizar_juego(ruta, requiere_settings=False)
            if not respaldos_sala(juego):
                self.configurar_carpeta()
                return
            if not messagebox.askyesno(
                "Restaurar configuración de sala",
                "Confirma que cerraste SSSS y cualquier otra ventana de SSSS Online. "
                "¿Restaurar los archivos anteriores a la sala?",
                default=messagebox.NO, parent=self.raiz,
            ):
                return
            for archivo, respaldo in respaldos_sala(juego):
                respaldo.replace(archivo)
            self.configurar_carpeta()
        except (OSError, ValueError) as error:
            messagebox.showerror("Restaurar configuración de sala", str(error), parent=self.raiz)

    def programar_configuracion(self, *_):
        if self.revision_ruta is not None:
            self.raiz.after_cancel(self.revision_ruta)
        self.ruta_preparada = None
        self.controles()
        self.revision_ruta = self.raiz.after(350, self.configurar_carpeta)

    def configurar_carpeta(self):
        self.revision_ruta = None
        ruta = self.ruta.get().strip()
        if self.cerrando or not ruta:
            return
        try:
            juego = localizar_juego(ruta, requiere_settings=False)
            restaurar_sala_al_abrir(juego)
            preparar_instalacion(juego, self.perfil)
        except Exception as error:
            self.detalle.set(str(error))
        else:
            self.ruta_preparada = juego
            self.detalle.set("Configuración del juego lista.")
        self.controles()

    def instalar_guardado(self, *, solo_monedas=False):
        try:
            if not self.ruta.get().strip():
                raise ValueError("Selecciona la carpeta que contiene SSSS.exe.")
            juego = localizar_juego(self.ruta.get())
            destino = destino_partida(juego / "steam_settings")
            reemplazar = destino.exists()
            if solo_monedas and not reemplazar:
                raise ValueError("Abre SSSS una vez para crear tu partida y luego ciérralo.")
        except Exception as error:
            messagebox.showerror("Partida base", str(error), parent=self.raiz)
            return
        aviso = ("Cierra SSSS. Se aplicarán los escenarios, las compras y las monedas de la partida base y se activará el desbloqueo de personajes. "
                 "Si se modifica tu partida, se guardará una copia.")
        titulo = "Aplicar monedas" if solo_monedas else "Instalar partida base"
        if solo_monedas:
            aviso = "Cierra SSSS. Se aplicará el saldo del paquete y se guardará un respaldo."
        if not messagebox.askyesno(titulo, aviso + "\n\n¿Continuar?",
                                   default=messagebox.NO, parent=self.raiz):
            return
        self.instalando_partida = True
        self.controles()
        self.estado.set("Aplicando monedas…" if solo_monedas else "Instalando partida base…")

        def trabajar():
            try:
                resultado = instalar_partida(destino, online=True, reemplazar=reemplazar,
                                            solo_monedas=solo_monedas)
                resultado = resultado or "Se conservó una partida creada durante la instalación."
                if not solo_monedas:
                    activar_personajes(juego)
                    resultado += " Desbloqueo de personajes activado en el parche."
                self.eventos.put(("partida_instalada", resultado))
            except Exception as error:
                self.eventos.put(("partida_error", str(error)))
        Thread(target=trabajar).start()

    def mostrar_modo(self):
        if self.modo.get() == "lan":
            self.ayuda_online.grid_remove()
            self.opciones_lan.grid()
        else:
            self.opciones_lan.grid_remove()
            self.ayuda_online.grid()

    def guardar_preferencias(self):
        archivo = preferencias_locales()
        try:
            archivo.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            archivo.write_text(json.dumps({"modo": self.modo.get(), "lanzador": self.lanzador}), encoding="utf-8")
        except OSError:
            self.detalle.set("No se pudo guardar la configuración para la próxima vez.")

    def cambiar_modo(self):
        lan = self.modo.get() == "lan"
        self.mostrar_modo()
        self.guardar_preferencias()
        self.controles()
        if self.perfil is not None:
            self.comandos.put(("pausar" if lan else "continuar", None))
        if lan:
            self.estado.set("Red local")
            self.aviso.set("Prepara SSSS para buscar salas en tu red local.")
        elif self.perfil is not None:
            self.estado.set("SSSS Online")
            self.aviso.set("Usa Crear o Unirse para jugar por Internet.")
        elif self.api and not self.intento_sesion:
            self.vincular(automatico=True)
        else:
            self.estado.set("Sin conexión")
            self.aviso.set("Vincula Discord para usar SSSS Online.")

    def iniciar_lan(self):
        ruta = self.ruta.get().strip().strip('"')
        if not ruta:
            self.estado.set("Falta la carpeta del juego")
            self.aviso.set("Selecciona la carpeta donde está SSSS.exe.")
            self.campo_ruta.focus_set()
            return
        self.guardar_preferencias()
        if self.sala_invitada:
            self.comandos.put(("retirar", self.sala_invitada))
            self.sala_invitada = None
        self.cancelacion.clear()
        self.activa = True
        self.estado.set("Preparando red local…")
        self.controles()
        Thread(target=self.trabajar, args=(ruta, None, None)).start()

    def actualizar_pestanas(self):
        for nombre, boton in self.pestanas.items():
            boton.configure(style="Principal.TButton" if nombre == self.vista else "TButton")
            boton.state(["selected" if nombre == self.vista else "!selected"])

    def mostrar_vista(self, nombre):
        if nombre == self.vista:
            return
        if self.transicion is not None:
            self.raiz.after_cancel(self.transicion)
            self.transicion = None
        anterior = self.vistas[self.vista]
        nueva = self.vistas[nombre]
        direccion = 1 if PESTANAS.index(nombre) > PESTANAS.index(self.vista) else -1
        self.vista = nombre
        self.actualizar_pestanas()
        self.pestanas[nombre].focus_set()
        nueva.lift()

        def paso(indice):
            progreso = 1 - (1 - indice / 9) ** 3
            anterior.place(relx=-direccion * progreso, relwidth=1, relheight=1)
            nueva.place(relx=direccion * (1 - progreso), relwidth=1, relheight=1)
            if indice == 9:
                anterior.place_forget()
                self.transicion = None
            else:
                self.transicion = self.raiz.after(16, paso, indice + 1)

        paso(0)

    def campo_con_boton(self, panel, fila, variable, texto, accion):
        renglon = ttk.Frame(panel)
        renglon.grid(row=fila, column=0, sticky="ew", pady=(4, 0))
        campo = ttk.Entry(renglon, textvariable=variable)
        campo.pack(side="left", fill="x", expand=True, ipady=3)
        boton = ttk.Button(renglon, text=texto, command=accion)
        boton.pack(side="right", padx=(8, 0))
        return campo, boton

    def elegir_carpeta(self):
        inicial = Path(self.ruta.get()).expanduser()
        carpeta = filedialog.askdirectory(parent=self.raiz, title="Carpeta de SSSS.exe",
                                          initialdir=inicial if inicial.is_dir() else Path.home())
        if carpeta:
            self.ruta.set(carpeta)

    def copiar_codigo(self):
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(self.codigo_creado.get())
        self.detalle.set("Código copiado.")

    def cambiar_sesion_discord(self):
        if self.perfil is None:
            self.vincular()
            return
        try:
            archivo_sesion().unlink(missing_ok=True)
        except OSError as error:
            messagebox.showerror("Desconectar Discord", str(error), parent=self.raiz)
            return
        self.desconectando_discord = True
        self.estado.set("Desconectando Discord…")
        self.controles()
        self.comandos.put(("salir", None))

    def vincular(self, automatico=False):
        self.intento_sesion = True
        self.cancelacion.clear()
        self.vinculando = True
        self.estado.set("Comprobando sesión de Discord…")
        self.aviso.set("Buscando una sesión guardada en esta PC.")
        self.controles()
        Thread(target=self.autorizar, args=(automatico,)).start()

    def copiar_enlace_discord(self):
        if self.enlace_discord:
            self.raiz.clipboard_clear()
            self.raiz.clipboard_append(self.enlace_discord)
            self.aviso.set("Enlace copiado. Pégalo en tu navegador para autorizar Discord.")

    def autorizar(self, automatico):
        aviso = ""
        try:
            resultado = recuperar_sesion(self.api)
            if resultado is None and not automatico and not self.cancelacion.is_set():
                resultado = vincular_discord(
                    self.api, self.cancelacion,
                    lambda texto: self.eventos.put(("discord_aviso", texto)),
                    lambda url: self.eventos.put(("discord_enlace", url)),
                )
                if resultado is not None:
                    try:
                        guardar_sesion(self.api, resultado[1])
                    except OSError:
                        aviso = "No se pudo guardar la sesión en esta PC."
            if resultado is not None:
                perfil, token = resultado
                resultado = perfil, token, descargar_avatar(perfil), aviso
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.eventos.put(("discord_error", str(error)))
        else:
            self.eventos.put(("discord_perfil", resultado))

    def mostrar_perfil(self, perfil, token, avatar, aviso=""):
        self.perfil = perfil
        self.identidad.set(f"{perfil.nombre}\nID de juego {perfil.steam_id}")
        if avatar:
            try:
                self.imagen_avatar = tk.PhotoImage(data=avatar, format="png")
            except tk.TclError:
                self.imagen_avatar = None
            else:
                self.avatar.configure(image=self.imagen_avatar, padding=(0, 0, 10, 0))
        self.estado.set("Discord vinculado")
        self.aviso.set("Cierra SSSS antes de crear o unirte a una sala.")
        if aviso:
            self.detalle.set(aviso)
        Thread(target=mantener_directorio,
               args=(self.api, token, self.comandos,
                     lambda evento, dato: self.eventos.put((evento, dato))),
               daemon=True).start()

    def mostrar_salas(self, salas):
        heredada = next((sala for sala in salas if sala.get("soy_anfitrion")
                         and sala.get("preparando")), None)
        if heredada and heredada["id"] != self.sala_heredada:
            self.capacidad.set(str(heredada["capacidad"]))
            if not self.activa and self.modo.get() == "online":
                self.mostrar_vista("crear")
                self.aviso.set("Ahora eres anfitrión. Cierra SSSS y pulsa Reabrir sala.")
        self.sala_heredada = heredada["id"] if heredada else None
        self.crear.configure(text="Reabrir sala" if self.sala_heredada else "Crear sala")
        seleccion = self.tabla.selection()
        self.salas = {sala["id"]: sala for sala in salas}
        for indice, sala in enumerate(salas):
            ident = sala["id"]
            ocupacion = ("Reabriendo" if sala.get("preparando")
                         else f'{sala["jugadores"]} / {sala["capacidad"]}')
            valores = (sala["anfitrion"], ocupacion)
            if self.tabla.exists(ident):
                self.tabla.item(ident, values=valores)
                self.tabla.move(ident, "", indice)
            else:
                self.tabla.insert("", indice, iid=ident, values=valores)
        for ident in self.tabla.get_children():
            if ident not in self.salas:
                self.tabla.delete(ident)
        if seleccion and seleccion[0] in self.salas:
            self.tabla.selection_set(seleccion[0])
        if not self.entrando:
            if self.sala_heredada:
                self.estado_salas.set("Ahora eres anfitrión. Cierra SSSS y pulsa Reabrir sala.")
            else:
                self.estado_salas.set("" if salas else "No hay salas visibles.")
        self.controles()

    def sala_seleccionada(self):
        seleccion = self.tabla.selection()
        return self.salas.get(seleccion[0]) if seleccion else None

    def entrar_doble_clic(self, evento):
        if self.tabla.identify_row(evento.y):
            self.entrar_sala()

    def entrar_sala(self):
        if self.entrar.instate(["disabled"]):
            return
        if not self.ruta.get().strip().strip('"'):
            self.estado_salas.set("Selecciona primero la carpeta de SSSS.")
            self.campo_ruta.focus_set()
            return
        sala = self.sala_seleccionada()
        self.entrando = True
        self.estado_salas.set(f'Entrando a la sala de {sala["anfitrion"]}…')
        self.controles()
        self.comandos.put(("unirse", sala["id"]))

    def iniciar(self, jugador, sala_directorio=None):
        if self.perfil is None:
            return
        ruta = self.ruta.get().strip().strip('"')
        if jugador == "A":
            capacidad = int(self.capacidad.get())
            codigo = secrets.token_hex(12)
            if capacidad > 2:
                codigo = f"{capacidad}-{codigo}"
        else:
            codigo = self.codigo.get().strip().lower()
        if not ruta:
            self.estado.set("Falta la carpeta del juego")
            self.aviso.set("Selecciona la carpeta donde está SSSS.exe.")
            self.campo_ruta.focus_set()
            return
        if not CODIGO_SALA.fullmatch(codigo):
            self.estado.set("Código inválido")
            self.aviso.set("Pega el código completo que te compartió el anfitrión.")
            self.campo_codigo.focus_set()
            return

        self.codigo_activo = codigo
        if jugador == "A":
            self.codigo_creado.set(codigo)
            self.invitacion.grid()
        else:
            self.codigo.set(codigo)
        self.detalle.set("")
        self.estado.set("Preparando la conexión")
        self.aviso.set("Comparte el código con los demás jugadores." if jugador == "A"
                       else "Esperando la sala del anfitrión.")
        if self.sala_invitada and not (jugador == "A" and self.sala_heredada):
            self.comandos.put(("retirar", self.sala_invitada))
        self.sala_invitada = sala_directorio
        self.cancelacion.clear()
        self.activa = True
        self.anuncio_sala = ({"codigo": codigo, "jugadores": 1}
                             if jugador == "A" and (self.publicar_sala.get() or self.sala_heredada)
                             else None)
        self.controles()
        if jugador == "A":
            self.copiar.state(["!disabled"])
        Thread(target=self.trabajar, args=(ruta, jugador, codigo, self.lanzador)).start()

    def mostrar_aviso_juego(self, texto):
        self.aviso_juego.set(texto)
        if texto:
            self.etiqueta_juego.pack(anchor="w", pady=(4, 0), before=self.etiqueta_aviso)
        else:
            self.etiqueta_juego.pack_forget()

    def trabajar(self, ruta, jugador, codigo, lanzador=""):
        def informar(estado, texto):
            self.eventos.put((estado, texto))

        def iniciar_juego(carpeta):
            detener = Event()
            errores_cierre = []

            def lanzar():
                try:
                    abrir_juego(carpeta / "SSSS.exe", lanzador, detener,
                                lambda texto: informar("juego_arrancado", texto))
                except ErrorCierreJuego as error:
                    errores_cierre.append(error)
                    informar("juego_arrancado", str(error))
                except Exception as error:
                    informar("juego_arrancado", f"No se pudo abrir SSSS. {error}")

            def cerrar():
                detener.set()
                hilo.join()
                if errores_cierre:
                    raise errores_cierre[0]

            if self.cancelacion.is_set():
                return lambda: None
            informar("abrir_juego", "")
            hilo = Thread(target=lanzar)
            hilo.start()
            return cerrar

        error = ""
        try:
            if jugador is None:
                ejecutar_lan(ruta, self.cancelacion, informar)
            else:
                ejecutar_sala(ruta, jugador, codigo, informar=informar,
                              cancelado=self.cancelacion.is_set, perfil=self.perfil,
                              al_preparar=iniciar_juego)
        except Exception as excepcion:
            error = str(excepcion) or type(excepcion).__name__
        finally:
            self.eventos.put(("fin", error))

    def controles(self):
        ocupada = (self.activa or self.vinculando or self.entrando or self.cerrando
                   or self.instalando_partida or self.desconectando_discord)
        self.boton_restaurar.state(["disabled" if ocupada else "!disabled"])
        lista = self.ruta_preparada is not None and not ocupada
        self.boton_monedas.state(["!disabled" if lista else "disabled"])
        self.boton_partida.state(["!disabled" if lista else "disabled"])
        online = self.modo.get() == "online"
        habilitar_sala = "!disabled" if online and self.perfil is not None and lista else "disabled"
        self.discord.configure(text="Desconectar Discord" if self.perfil else "Vincular Discord")
        puede_discord = not ocupada and (self.perfil is not None or (online and self.api))
        self.discord.state(["!disabled" if puede_discord else "disabled"])
        self.buscar.state(["disabled" if ocupada else "!disabled"])
        if LINUX:
            self.selector_lanzador.state(["disabled" if ocupada else "!disabled"])
            self.boton_lanzador.state(["disabled" if ocupada else "!disabled"])
        for nombre in ("crear", "unirse"):
            self.pestanas[nombre].state(["!disabled" if online else "disabled"])
        for boton in self.radios_modo:
            boton.state(["disabled" if ocupada else "!disabled"])
        self.activar_lan.state(["!disabled" if not online and lista else "disabled"])
        for control in (self.crear, self.unirse, self.publicar, self.elegir_capacidad):
            control.state([habilitar_sala])
        sala = self.sala_seleccionada()
        puede_entrar = (habilitar_sala == "!disabled" and sala is not None
                        and not sala.get("preparando") and not sala.get("soy_anfitrion")
                        and not sala.get("cerrada")
                        and sala["jugadores"] < sala["capacidad"])
        self.entrar.state(["!disabled" if puede_entrar else "disabled"])
        for campo in (self.campo_ruta, self.campo_codigo):
            campo.state(["readonly" if ocupada else "!readonly"])
        self.detener.state(["!disabled" if self.activa and not self.cancelacion.is_set()
                            else "disabled"])

    def cancelar(self):
        self.mostrar_aviso_juego("")
        if self.sala_invitada:
            self.comandos.put(("retirar", self.sala_invitada))
            self.sala_invitada = None
        self.cancelacion.set()
        self.detener.state(["disabled"])
        self.estado.set("Finalizando sesión…")
        self.aviso.set("Cerrando el juego y restaurando la configuración de SSSS."
                       if self.codigo_activo else "Restaurando la configuración de SSSS.")

    def cerrar(self):
        if self.cerrando:
            return
        if self.activa and not self.cancelacion.is_set():
            if self.codigo_creado.get():
                aviso = "Tienes una sala creada."
            elif self.codigo_activo:
                aviso = "Estás participando en una sala."
            else:
                aviso = "La sesión de red local está activa."
            if not messagebox.askyesno("Salir de SSSS Online",
                                       f"{aviso} ¿Quieres salir de SSSS Online?",
                                       default=messagebox.NO, parent=self.raiz):
                return
        if self.activa:
            self.cerrando = True
            self.cancelar()
        elif self.vinculando:
            self.cerrando = True
            self.cancelacion.set()
        else:
            self.cerrar_directorio()

    def cerrar_directorio(self):
        if self.desconectando_discord:
            self.cerrando = True
            return
        if self.perfil is None:
            self.raiz.destroy()
            return
        self.cerrando = True
        self.estado.set("Cerrando Descubrir…")
        self.controles()
        self.comandos.put(("salir", None))

    def leer_eventos(self):
        while True:
            try:
                evento, texto = self.eventos.get_nowait()
            except Empty:
                break

            if evento == "directorio_cerrado":
                if self.cerrando:
                    self.raiz.destroy()
                    return
                self.desconectando_discord = False
                self.perfil = None
                self.identidad.set("Discord sin vincular")
                self.avatar.configure(image="", padding=0)
                self.imagen_avatar = None
                self.mostrar_salas([])
                self.estado_salas.set("")
                self.estado.set("Discord desconectado")
                self.aviso.set("Puedes vincular otra cuenta de Discord.")
                self.controles()
                continue
            if evento in ("partida_instalada", "partida_error"):
                self.instalando_partida = False
                self.controles()
                self.estado.set("Partida base" if evento == "partida_instalada" else "Error al instalar la partida")
                self.aviso.set(texto)
            elif evento == "discord_aviso":
                self.aviso.set(texto)
            elif evento == "discord_enlace":
                if not self.cerrando and not self.cancelacion.is_set():
                    self.enlace_discord = texto
                    self.copiar_discord.pack(side="right", padx=6)
            elif evento in ("discord_error", "discord_perfil"):
                self.enlace_discord = None
                self.copiar_discord.pack_forget()
                self.vinculando = False
                if self.cerrando:
                    self.raiz.destroy()
                    return
                if evento == "discord_error":
                    self.estado.set("No se pudo vincular Discord")
                    self.aviso.set(texto)
                elif texto is not None:
                    self.mostrar_perfil(*texto)
                else:
                    self.estado.set("Sin conexión")
                    self.aviso.set("Vincula Discord para usar tu perfil de SSSS.")
                self.controles()
            elif evento == "salas":
                self.mostrar_salas(texto)
            elif evento in ("sala_error", "salas_error"):
                if evento == "sala_error":
                    self.entrando = False
                self.estado_salas.set(texto)
                self.controles()
            elif evento == "sala_elegida":
                self.entrando = False
                self.estado_salas.set("")
                identificador, codigo = texto
                self.codigo.set(codigo)
                self.iniciar("B", sala_directorio=identificador)
                self.controles()
            elif evento == "juego_arrancado":
                if not self.cancelacion.is_set():
                    self.mostrar_aviso_juego(texto)
            elif evento == "fin":
                self.mostrar_aviso_juego("")
                self.activa = False
                if self.sala_invitada and "-" in self.codigo_activo:
                    self.comandos.put(("retirar", self.sala_invitada))
                    self.sala_invitada = None
                if self.anuncio_sala:
                    self.comandos.put(("cerrar", None))
                    self.anuncio_sala = None
                self.controles()
                self.copiar.state(["disabled"])
                self.invitacion.grid_remove()
                self.codigo_creado.set("")
                self.codigo_activo = ""
                self.detalle.set("")
                self.rutas_conexion.set("")
                self.ping_jugadores.set("")
                if self.cerrando:
                    if texto:
                        messagebox.showerror("No se pudo finalizar la sesión", texto, parent=self.raiz)
                    self.cerrar_directorio()
                    continue
                self.estado.set("Error de sesión" if texto else "Sesión finalizada")
                self.aviso.set(texto or "Ya puedes crear o unirte a otra sala.")
                if self.sala_heredada and self.modo.get() == "online":
                    self.mostrar_vista("crear")
                    self.aviso.set("Ahora eres anfitrión. Cierra SSSS y pulsa Reabrir sala.")
            elif not self.cancelacion.is_set():
                if evento == "abrir_juego":
                    self.mostrar_aviso_juego("Abriendo el juego...")
                elif evento == "detalle":
                    self.detalle.set(texto)
                elif evento == "ping":
                    self.ping_jugadores.set(texto)
                elif evento == "rutas":
                    self.rutas_conexion.set(texto)
                elif evento == "ocupacion":
                    if self.anuncio_sala and texto > 0:
                        self.anuncio_sala["jugadores"] = texto
                        self.comandos.put(("publicar", self.anuncio_sala.copy()))
                else:
                    titulos = {"preparando": "Configurando SSSS",
                               "buscando": "Contactando a SSSS Online",
                               "esperando": "Esperando al otro jugador",
                               "conectando": "Abriendo enlace directo",
                               "lan_lista": "Red local lista",
                               "listo": "Enlace directo listo"}
                    self.estado.set(titulos[evento])
                    if (self.anuncio_sala and "-" not in self.anuncio_sala["codigo"]
                            and evento in ("esperando", "listo")):
                        self.anuncio_sala["jugadores"] = 2 if evento == "listo" else 1
                        self.comandos.put(("publicar", self.anuncio_sala.copy()))
                    if evento == "listo":
                        if self.sala_invitada:
                            self.comandos.put(("confirmar", self.sala_invitada))
                        texto = ("El anfitrión crea la sala dentro del juego y el invitado "
                                 "la busca. Al finalizar la sesión, SSSS se cerrará automáticamente.")
                    self.aviso.set(texto)
        self.raiz.after(75, self.leer_eventos)


def main(estado_actualizacion=""):
    raiz = tk.Tk()
    Ventana(raiz, estado_actualizacion)
    raiz.mainloop()


if __name__ == "__main__":
    main()
