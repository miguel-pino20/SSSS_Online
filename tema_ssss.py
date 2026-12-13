"""Paleta de SSSS Online para el GUI y el actualizador."""

from tkinter import ttk


def aplicar_tema(raiz):
    fondo = "#0b1120"
    panel = "#17243b"
    borde = "#425675"
    texto = "#f4efe1"
    suave = "#b4c2da"
    dorado = "#e5bc61"
    tinta = "#211709"
    inactivo = "#8796ae"

    estilo = ttk.Style(raiz)
    estilo.theme_use("clam")
    raiz.configure(background=fondo)
    raiz.option_add("*TCombobox*Listbox.background", panel)
    raiz.option_add("*TCombobox*Listbox.foreground", texto)
    raiz.option_add("*TCombobox*Listbox.selectBackground", dorado)
    raiz.option_add("*TCombobox*Listbox.selectForeground", tinta)

    estilo.configure(".", background=fondo, foreground=texto,
                     bordercolor=borde, lightcolor=borde, darkcolor=borde)
    estilo.configure("Titulo.TLabel", foreground=dorado,
                     font=("TkDefaultFont", 22, "bold"))
    estilo.configure("Estado.TLabel", foreground=dorado,
                     font=("TkDefaultFont", 11, "bold"))
    estilo.configure("Detalle.TLabel", foreground=suave)
    estilo.configure("TButton", background=panel, padding=(9, 5))
    estilo.map("TButton", background=[("disabled", fondo), ("active", "#263a59")],
               foreground=[("disabled", inactivo)], bordercolor=[("focus", dorado)])
    estilo.configure("Principal.TButton", background=dorado, foreground=tinta)
    estilo.map("Principal.TButton",
               background=[("disabled", panel), ("pressed", "#c79a46"), ("active", "#f5d486")],
               foreground=[("disabled", inactivo), ("!disabled", tinta)])
    for control in ("TEntry", "TCombobox"):
        estilo.configure(control, fieldbackground=panel, background=panel, foreground=texto,
                         insertcolor=texto, selectbackground=dorado, selectforeground=tinta,
                         arrowcolor=dorado)
        estilo.map(control, fieldbackground=[("disabled", fondo), ("readonly", panel)],
                   foreground=[("disabled", inactivo)], bordercolor=[("focus", dorado)])
    for control in ("TCheckbutton", "TRadiobutton"):
        estilo.configure(control, indicatorbackground=panel, indicatorforeground=tinta)
        estilo.map(control, indicatorbackground=[("disabled", panel), ("selected", dorado)],
                   foreground=[("disabled", inactivo)], background=[("active", panel)])
    estilo.configure("Treeview", background=panel, fieldbackground=panel, foreground=texto)
    estilo.configure("Treeview.Heading", background="#263a59", foreground=dorado)
    estilo.map("Treeview", background=[("selected", dorado)], foreground=[("selected", tinta)])
    estilo.map("Treeview.Heading", background=[("active", panel)])
    estilo.configure("TScrollbar", background=panel, troughcolor=fondo, arrowcolor=dorado)
    estilo.configure("TProgressbar", background=dorado, troughcolor=panel)
