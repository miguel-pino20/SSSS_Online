# Política de privacidad de SSSS Online

**Vigente desde el 11 de diciembre de 2026.**

SSSS Online es un auxiliar comunitario para crear y encontrar partidas en línea de *Saint Seiya: Soldiers’ Soul*. Esta política cubre el auxiliar y los servicios de coordinación e identificación alojados en Jellymangel.

## Datos que usamos

- **Perfil de Discord.** Cuando autorizas el permiso `identify`, Jellymangel obtiene tu ID de Discord y tu nombre visible o nombre de usuario. Usa el ID para asignarte un identificador de jugador estable y devuelve al auxiliar el nombre que mostrará el juego. La base de datos de perfiles conserva la asociación entre el ID de Discord y el identificador de juego. La API usa el token de Discord durante la autorización para consultar tu perfil y no lo guarda para usos posteriores.
- **Conexión de la partida.** Al usar un código de sala, el coordinador recibe tu dirección IP pública y tu puerto UDP y los comparte con los demás participantes de esa sala para abrir conexiones directas. Si tu auxiliar detecta una dirección IPv4 local, el coordinador la comparte junto con el puerto local únicamente con participantes de la misma sala que tienen la misma IP pública y también ofrecen su dirección local. El coordinador mantiene esa información temporalmente en memoria. Los datos de la partida viajan entre los equipos de los jugadores.
- **Configuración local.** El auxiliar escribe el nombre y el identificador de juego en los archivos de configuración de tu copia de SSSS. Si había un archivo de configuración de usuario, el auxiliar conserva una copia local del original.
- **Avatar y listado de salas.** Al vincular Discord, el auxiliar descarga tu avatar desde los servidores de imágenes de Discord para mostrarlo en tu equipo. Si eliges mostrar una sala en el listado, Jellymangel muestra a otros usuarios vinculados el nombre del anfitrión y la ocupación de la sala. Guarda temporalmente el estado de la sala en memoria para facilitar el ingreso y, cuando es posible, ofrecer el anuncio a otro jugador si sale el anfitrión.
- **Sesión recordada.** El auxiliar guarda un identificador temporal de sesión de Jellymangel en la carpeta de datos de tu usuario para recuperar el perfil al abrirlo de nuevo. La sesión dura 30 días desde la vinculación. Jellymangel guarda una huella del identificador y los datos del perfil (ID de Discord, nombre, ID de juego y URL del avatar) para recuperar la sesión después de reiniciar el servicio.

## Conservación y eliminación

La asociación entre tu ID de Discord y tu identificador de juego se conserva para que puedas usar el mismo perfil en sesiones posteriores. Puedes revocar el acceso en **Ajustes de usuario → Aplicaciones autorizadas** de Discord. Para solicitar acceso, corrección o eliminación de la asociación que guarda Jellymangel, escribe al contacto indicado abajo. Borrar el perfil del servidor y revocar la autorización son acciones independientes. Los archivos locales pueden revisarse en la carpeta `steam_settings`.

## Responsable y contacto

- Responsable de SSSS Online: **.dragonlucario**
- Contacto: [servidor de Discord](https://discord.gg/UtWYMaPbE). Si quieres consultar o eliminar tus datos, pide hablar en privado con el equipo de SSSS Online antes de compartir información de tu cuenta.

El inicio de sesión se realiza en Discord, que trata tus datos conforme a su propia [Política de privacidad](https://discord.com/privacy).
