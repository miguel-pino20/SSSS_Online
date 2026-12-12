# Identidad de Discord para SSSS

La API de perfiles funciona aparte del coordinador UDP. La ventana **Descubrir GUI** usa Discord para obtener el perfil y Jellymangel devuelve un ID de juego estable. Los dos servicios pueden compartir servidor y el tráfico de SSSS sigue viajando entre las PCs.

## Activar la API en Jellymangel

La URL para este proyecto es `https://jellymangel.ddns.net/ssss`. Si ya está
instalado el servicio `ssss-discord.service`, registra
`https://jellymangel.ddns.net/ssss/v1/discord/retorno` en la aplicación de Discord,
guarda `DISCORD_CLIENT_ID` y `DISCORD_CLIENT_SECRET` en
`/etc/ssss-discord.env` con permisos `0600` y reinicia el servicio.
`/ssss/salud` muestra si se cargaron las credenciales.

Para instalarlo en otro servidor:

1. Elige una URL HTTPS para la API, por ejemplo `https://tu-dominio/ssss`. En el Portal de desarrolladores de Discord, crea la aplicación y registra esa URL más `/v1/discord/retorno` en OAuth2 → Redirects.
2. Copia `jellymangel_discord.py`, `perfil_discord.py` y `configuracion_juego.py` al servidor. Ejecuta con Python 3.8 o posterior, con estas variables en el entorno del servicio:

   ```text
   SSSS_API_URL=https://tu-dominio/ssss
   DISCORD_CLIENT_ID=ID_DE_LA_APLICACION
   DISCORD_CLIENT_SECRET=SECRETO_DE_LA_APLICACION
   ```

   Guarda el secreto en la configuración privada del servicio. Inicia la API con `python3 -B jellymangel_discord.py --base-datos /ruta/persistente/perfiles-discord.sqlite3`. El usuario del servicio debe poder escribir en ese directorio. Conserva esa base de datos al actualizar para mantener los IDs asignados.
3. En el proxy HTTPS, dirige el prefijo público a `127.0.0.1:8765` y quita el prefijo al reenviar. Ejemplo para un servidor Nginx que ya sirve HTTPS:

   ```nginx
   location /ssss/ {
       access_log off;
       proxy_pass http://127.0.0.1:8765/;
   }
   ```

   Consulta `https://tu-dominio/ssss/salud` para verificar que el proxy llega a la API.

## Abrir la interfaz

El archivo `jellymangel-api.txt` ya contiene la URL base de Jellymangel. También se puede indicar con la variable `SSSS_API_URL`. Abre el lanzador gráfico de Descubrir, pulsa **Vincular Discord** y autoriza el perfil en el navegador. El nombre y el ID se muestran en solo lectura. Al iniciar una sala se guardan en `steam_settings/configs.user.ini` y el original se conserva como `configs.user.ini.antes-perfil-discord` si ya existía.

La vinculación es necesaria para crear o unirse desde el GUI. El coordinador UDP y los lanzadores de consola conservan el flujo por código. Si SSSS tenía otro SteamID, las partidas guardadas asociadas a ese ID pueden quedar en el perfil anterior.
