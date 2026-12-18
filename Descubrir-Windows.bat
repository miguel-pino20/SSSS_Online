@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if exist ".venv-descubrir\Scripts\python.exe" goto usar_local
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto usar_py
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto usar_python
echo Se necesita Python 3.10 o posterior.
set "resultado=1"
goto fin

:usar_local
".venv-descubrir\Scripts\python.exe" -B preparar_descubrir.py
goto preparado

:usar_py
py -3 -B preparar_descubrir.py
goto preparado

:usar_python
python -B preparar_descubrir.py

:preparado
if errorlevel 1 (
    set "resultado=1"
    goto fin
)
".venv-descubrir\Scripts\python.exe" -B descubrimiento_sin_vpn.py %*
set "resultado=%errorlevel%"

:fin
echo.
pause
exit /b %resultado%
