"""Prepara el entorno local de Descubrir para Windows y Linux."""

import os
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parent
ENTORNO = BASE / ".venv-descubrir"
PYTHON = ENTORNO / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def preparar():
    if not PYTHON.is_file():
        print("Creando el entorno de SSSS Online...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(ENTORNO)], check=True)
    if subprocess.call([str(PYTHON), "-c", "import sys; sys.exit(sys.version_info < (3, 10))"]):
        raise RuntimeError("El entorno local necesita Python 3.10 o posterior. "
                           "Renombra .venv-descubrir y vuelve a iniciar.")
    print("Comprobando dependencias de SSSS Online...", flush=True)
    subprocess.run([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                    "--quiet", "--no-input", "-r", str(BASE / "requirements-descubrir.txt")], check=True)
    subprocess.run([str(PYTHON), "-B", "-c", "import transporte_directo"], cwd=BASE, check=True)


if __name__ == "__main__":
    try:
        preparar()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print("No se pudo preparar SSSS Online. Comprueba la conexión, los permisos "
              "de la carpeta y que Python incluya venv y pip.", error, file=sys.stderr)
        sys.exit(1)
