# SSSS_Online

Al crear una sala de SSSS Online o entrar por código o desde el listado, el
auxiliar abre SSSS automáticamente. Espera a que aparezca la ventana y a que
el auxiliar indique «Enlace directo listo» antes de crear o buscar la partida
en Batalla de jugador. Al pulsar **Finalizar sesión**, el auxiliar cierra el
juego que abrió y restaura la configuración.

En Linux, elige **Wine o Proton** en **Configuración**. Usa **Examinar…** si tu
versión está en otra carpeta. La selección se guarda para la próxima vez.
La detección de la ventana requiere `wmctrl` y una sesión X11 o XWayland.
Para Proton se usa `umu-run` si está disponible, incluido el que instala
Lutris. También se puede iniciar Proton desde una instalación local de Steam.
