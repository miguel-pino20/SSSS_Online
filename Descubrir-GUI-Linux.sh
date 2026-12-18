#!/usr/bin/env bash
cd -- "$(dirname -- "${BASH_SOURCE[0]}")" || exit 1

python=python3
if [[ -x .venv-descubrir/bin/python ]]; then
    python=.venv-descubrir/bin/python
fi
if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    echo "Se necesita Python 3.10 o posterior." >&2
    exit 1
fi
"$python" -B preparar_descubrir.py || exit 1
exec .venv-descubrir/bin/python -B interfaz_descubrir.py "$@"
