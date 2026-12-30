"""Editor de intervenciones del comentarista."""
import subprocess
import tkinter as tk
from threading import Thread, Event
from queue import Queue
from catalogo_voces import enviar
from tkinter import messagebox, ttk

import texto_voz
from narracion import FRASES, TECNICAS
from personajes import PRIMERO, ATAQUE


def abrir_editor(raiz):
    try:
        datos = texto_voz.leer()
    except (OSError, ValueError) as error:
        messagebox.showerror("Texto a voz", str(error), parent=raiz)
        return
    ventana = tk.Toplevel(raiz)
    ventana.title("Comentarios personalizados")
    ventana.transient(raiz)
    ventana.grab_set()
    panel = ttk.Frame(ventana, padding=18)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(5, weight=1)
    activo = tk.BooleanVar(ventana, value=datos["activo"] or not datos["frases"] and "alternar" not in datos)
    alternar = tk.BooleanVar(ventana, value=datos.get("alternar", False))
    ttk.Checkbutton(panel, text="Usar texto a voz en las peleas", variable=activo).grid(row=0, sticky="w")
    ttk.Checkbutton(panel, text="Alternar con la narración original", variable=alternar).grid(row=1, sticky="w")
    fila = ttk.Frame(panel)
    fila.grid(row=2, sticky="ew", pady=10)
    especiales = sorted({nombre for _, voces in TECNICAS.values() for _, nombre in voces.values()})
    eventos = ["inicio", "primer golpe", *list(FRASES)[1:], *especiales]
    personajes = ["Cualquiera", *sorted(set(PRIMERO) | set(ATAQUE) | set(TECNICAS))]

    def selector(padre, titulo, opciones, ancho):
        grupo = ttk.Frame(padre)
        grupo.pack(side="left", padx=(0, 8))
        ttk.Label(grupo, text=titulo).pack(anchor="w")
        campo = ttk.Combobox(grupo, values=opciones, state="readonly", width=ancho)
        campo.current(0)
        campo.pack()
        return campo

    evento = selector(fila, "Evento o técnica", eventos, 29)
    jugador = selector(fila, "Atacante", personajes, 19)
    ttk.Label(panel, text="Una frase por línea, hasta 160 caracteres por frase.").grid(row=3, sticky="w")
    ayuda = ttk.Label(panel, style="Detalle.TLabel")
    ayuda.grid(row=4, sticky="w", pady=4)
    texto = tk.Text(panel, height=6, width=58, wrap="word", undo=True, padx=8, pady=8,
                    background="#17243b", foreground="#f4efe1", insertbackground="#e5bc61")
    texto.grid(row=5, sticky="nsew")
    ajustes = ttk.Frame(panel)
    ajustes.grid(row=6, sticky="ew", pady=10)
    voz = selector(ajustes, "Voz en español latino", list(texto_voz.VOCES), 19)
    voz.set(datos["voz"])
    velocidad = selector(ajustes, "Palabras por minuto", list(range(130, 221, 5)), 17)
    velocidad.set(str(datos["velocidad"]))
    guardadas = ttk.Combobox(panel, state="readonly")
    guardadas.grid(row=7, sticky="ew")
    ttk.Label(panel, text="Los cambios se aplican al volver a activar la narración.").grid(
        row=8, sticky="w", pady=8)
    botones = ttk.Frame(panel)
    botones.grid(row=9, sticky="ew")
    clave = None

    def conservar():
        if clave:
            lineas = [s.strip() for s in texto.get("1.0", "end").splitlines() if s.strip()]
            if lineas:
                datos["frases"][clave] = lineas
            else:
                datos["frases"].pop(clave, None)

    def cambiar(_=None):
        nonlocal clave
        conservar()
        admite = evento.get() in ("golpe", "primer golpe", "ataque fuerte", "combo")
        if not admite:
            jugador.current(0)
        jugador.configure(state="readonly" if admite else "disabled")
        clave = evento.get() + "|" + (jugador.get() if jugador.current() > 0 else "")
        texto.delete("1.0", "end")
        texto.insert("1.0", "\n".join(datos["frases"].get(clave, [])))
        texto.edit_reset()
        ayuda.configure(text="Requiere el modo Especiales." if evento.get() in especiales
                        else "Deja el campo vacío para recuperar las frases originales.")
        guardadas.configure(values=sorted(datos["frases"]))
        guardadas.set("Ver frases configuradas")

    def elegir(_):
        tipo, autor = guardadas.get().split("|", 1)
        evento.set(tipo)
        jugador.set(autor or "Cualquiera")
        cambiar()

    def probar(publicar=False):
        frase = texto.get("insert linestart", "insert lineend").strip()
        if not frase:
            messagebox.showinfo("Texto a voz", "Escribe una frase o coloca el cursor en ella.", parent=ventana)
            return
        parametros = frase, voz.get(), int(velocidad.get())
        destino = clave
        if publicar and not messagebox.askyesno("Publicar en Jellymangel",
                "Tu nombre de jugador, la frase y su audio serán visibles para los demás jugadores. "
                "¿Publicar esta línea?", parent=ventana):
            return
        escuchar.state(["disabled"])
        subir.state(["disabled"])
        def ejecutar():
            try:
                pcm = texto_voz.sintetizar(*parametros)
                if publicar:
                    enviar(destino, frase, pcm)
                    raiz.after(0, messagebox.showinfo, "Texto a voz", "Frase publicada en el catálogo.")
                else:
                    reproducir_pcm(pcm)
            except Exception as error:
                raiz.after(0, messagebox.showerror, "Texto a voz", str(error))
            finally:
                raiz.after(0, lambda: subir.winfo_exists() and subir.state(["!disabled"]))
                raiz.after(0, lambda: escuchar.winfo_exists() and escuchar.state(["!disabled"]))
        Thread(target=ejecutar, daemon=True).start()

    def guardar():
        conservar()
        for k, frases in datos["frases"].items():
            if any(len(f) > 160 for f in frases):
                messagebox.showerror("Texto a voz", f"Hay una frase demasiado larga en {k}.", parent=ventana)
                return
        datos.update(activo=activo.get(), alternar=alternar.get(), voz=voz.get(),
                     velocidad=int(velocidad.get()))
        try:
            texto_voz.guardar(datos)
        except OSError as error:
            messagebox.showerror("Texto a voz", str(error), parent=ventana)
            return
        ventana.destroy()

    escuchar = ttk.Button(botones, text="Escuchar línea", command=probar)
    escuchar.pack(side="left")
    subir = ttk.Button(botones, text="Publicar línea", command=lambda: probar(True))
    subir.pack(side="left", padx=6)
    ttk.Button(botones, text="Guardar", command=guardar, style="Principal.TButton").pack(side="right")
    ttk.Button(botones, text="Cancelar", command=ventana.destroy).pack(side="right", padx=8)
    evento.bind("<<ComboboxSelected>>", cambiar)
    jugador.bind("<<ComboboxSelected>>", cambiar)
    guardadas.bind("<<ComboboxSelected>>", elegir)
    cambiar()
    texto.focus_set()
    return ventana


def reproducir_pcm(pcm):
    subprocess.run(["ffplay", "-nodisp", "-autoexit", "-v", "error",
                    "-f", "s16le", "-ar", "24000", "-i", "pipe:0"],
                   input=pcm, timeout=30, check=True)


def abrir_catalogo(raiz):
    import catalogo_voces as api
    ventana = tk.Toplevel(raiz)
    ventana.title("Voces de la comunidad")
    ventana.transient(raiz)
    ventana.grab_set()
    panel = ttk.Frame(ventana, padding=16)
    panel.pack(fill="both", expand=True)
    estado = tk.StringVar(ventana)
    filtro = tk.StringVar(ventana)
    ttk.Label(panel, text="Busca por autor, personaje, evento o frase").pack(anchor="w")
    ttk.Entry(panel, textvariable=filtro).pack(fill="x", pady=6)
    tabla = ttk.Treeview(panel, columns=("usar", "evento", "autor", "texto"), show="headings",
                         selectmode="browse", height=10)
    for col, titulo, ancho in (("usar","Usar",58), ("evento","Evento",168),
                               ("autor","Autor",135), ("texto","Frase",330)):
        tabla.heading(col, text=titulo)
        tabla.column(col, width=ancho, stretch=col=="texto")
    barra = ttk.Scrollbar(panel, orient="vertical", command=tabla.yview)
    tabla.configure(yscrollcommand=barra.set)
    barra.pack(side="right", fill="y")
    tabla.pack(fill="both", expand=True)
    detalle = ttk.Label(panel, text="", wraplength=640)
    detalle.pack(anchor="w", pady=6)
    ttk.Label(panel, textvariable=estado).pack(anchor="w")
    fila = ttk.Frame(panel)
    fila.pack(fill="x", pady=(10,0))
    registros = {}
    elegidas = set()
    detener = Event()
    ocupado = False
    resultados = Queue()

    def cerrar():
        detener.set()
        ventana.destroy()

    def mostrar(*_):
        tabla.delete(*tabla.get_children())
        detalle.configure(text="")
        for i, r in registros.items():
            datos = (r["clave"].replace("|"," ").strip(), r["autor"], r["frase"])
            if filtro.get().casefold() in " ".join(datos).casefold():
                tabla.insert("", "end", iid=i, values=("Sí" if i in elegidas else "—", *datos))
        if not ocupado:
            estado.set(f"{len(elegidas)} seleccionadas de {len(registros)}. Doble clic para cambiar.")

    def ejecutar(tarea, mensaje):
        nonlocal ocupado
        if ocupado:
            return
        ocupado = True
        estado.set(mensaje)
        for boton in fila.winfo_children():
            boton.state(["disabled"])

        def hilo():
            try:
                resultados.put((tarea(), None))
            except Exception as exc:
                resultados.put((None, str(exc)))

        def revisar():
            nonlocal ocupado
            if resultados.empty():
                ventana.after(100, revisar)
                return
            valor, error = resultados.get()
            ocupado = False
            for boton in fila.winfo_children():
                boton.state(["!disabled"])
            if error:
                estado.set(error)
            elif valor == "guardado":
                estado.set("Selección guardada. Se aplicará al activar la narración.")
            elif isinstance(valor, list):
                registros.clear()
                registros.update((r["id"],r) for r in valor)
                elegidas.intersection_update(registros)
                mostrar()
            else:
                estado.set("Vista previa terminada.")

        Thread(target=hilo, daemon=True).start()
        ventana.after(100, revisar)

    def cambiar(_=None):
        i = tabla.focus()
        if not ocupado and i in registros:
            elegidas.symmetric_difference_update([i])
            tabla.set(i, "usar", "Sí" if i in elegidas else "—")
            estado.set(f"{len(elegidas)} seleccionadas. Guarda para aplicar los cambios.")

    def escuchar():
        r = registros.get(tabla.focus())
        if r:
            ejecutar(lambda: reproducir_pcm(api.descargar(r)), "Escuchando sin guardar…")

    def retirar():
        r = registros.get(tabla.focus())
        if not r or not r["propia"]:
            estado.set("Selecciona una frase que hayas publicado tú.")
            return
        if messagebox.askyesno("Retirar frase", "¿Retirar esta frase del catálogo para todos?", parent=ventana):
            def quitar():
                api.consultar("retirar", id=r["id"])
                return api.listar()
            ejecutar(quitar, "Retirando frase…")

    def guardar():
        def tarea():
            api.actualizar(carpeta, list(registros.values()), elegidas.copy(), detener, lambda _: None)
            return "guardado"
        ejecutar(tarea, "Guardando selección y descargando voces…")

    def seleccionar(_):
        detalle.configure(text=registros.get(tabla.focus(), {}).get("frase", ""))

    for titulo, accion in (("Elegir / quitar", cambiar), ("Escuchar", escuchar),
                           ("Retirar publicación", retirar), ("Guardar selección", guardar)):
        ttk.Button(fila, text=titulo, command=accion).pack(side="left", padx=3)
    filtro.trace_add("write", mostrar)
    tabla.bind("<<TreeviewSelect>>", seleccionar)
    tabla.bind("<Double-Button-1>", cambiar)
    tabla.bind("<space>", cambiar)
    ventana.protocol("WM_DELETE_WINDOW", cerrar)
    try:
        carpeta = api.carpeta_local()
        elegidas.update(api.seleccion(carpeta))
    except (ValueError, OSError) as exc:
        cerrar()
        messagebox.showerror("Catálogo", str(exc), parent=raiz)
        return
    ejecutar(api.listar, "Consultando Jellymangel…")
    return ventana
