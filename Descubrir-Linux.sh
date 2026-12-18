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

python=python3
if [[ -x .venv-descubrir/bin/python ]]; then
    python=.venv-descubrir/bin/python
fi
if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    echo "Se necesita Python 3.10 o posterior." >&2
    exit 1
fi
"$python" -B preparar_descubrir.py || exit 1
.venv-descubrir/bin/python -B descubrimiento_sin_vpn.py "$@"
resultado=$?
read -r -p "Pulsa Enter para cerrar..." _
exit "$resultado"
