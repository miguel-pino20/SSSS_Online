#!/usr/bin/env bash
cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1

if [[ -x .venv-descubrir/bin/python ]]; then
    exec .venv-descubrir/bin/python -B interfaz_descubrir.py
fi
exec python3 -B interfaz_descubrir.py
