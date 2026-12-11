#!/usr/bin/env bash
cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1

if [[ ! -t 0 ]]; then
    for terminal in xdg-terminal-exec gnome-terminal konsole xfce4-terminal xterm; do
        command -v "$terminal" >/dev/null 2>&1 || continue
        case "$terminal" in
            xdg-terminal-exec) exec "$terminal" bash "$PWD/Descubrir-Linux.sh" ;;
            gnome-terminal) exec "$terminal" -- bash "$PWD/Descubrir-Linux.sh" ;;
            *) exec "$terminal" -e bash "$PWD/Descubrir-Linux.sh" ;;
        esac
    done
    printf '%s\n' "Abre una terminal y ejecuta ./Descubrir-Linux.sh." >&2
    exit 1
fi

if command -v python3 >/dev/null 2>&1; then
    python3 descubrimiento_sin_vpn.py "$@"
    resultado=$?
else
    printf '%s\n' "Se necesita Python 3.8 o posterior."
    resultado=1
fi

read -r -p "Pulsa Enter para cerrar..." _
exit "$resultado"
