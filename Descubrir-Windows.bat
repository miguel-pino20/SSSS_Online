@echo off
setlocal
cd /d "%~dp0"
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto usar_py
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto usar_python
echo Se necesita Python 3.10 o posterior.
set "resultado=1"
goto fin

:usar_py
py -3 "%~dp0descubrimiento_sin_vpn.py" %*
set "resultado=%errorlevel%"
goto fin

:usar_python
python "%~dp0descubrimiento_sin_vpn.py" %*
set "resultado=%errorlevel%"

:fin
echo.
pause
exit /b %resultado%
