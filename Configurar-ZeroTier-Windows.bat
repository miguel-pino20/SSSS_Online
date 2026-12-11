@echo off
setlocal
cd /d "%~dp0"
echo Cierra SSSS y Descubrir antes de configurar.
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 goto usar_py
python -c "import sys" >nul 2>&1
if not errorlevel 1 goto usar_python
echo Se necesita Python 3.8 o posterior.
set "resultado=1"
goto fin

:usar_py
py -3 "%~dp0auxiliar_ssss.py" --zerotier 192.168.158.12 %*
set "resultado=%errorlevel%"
goto fin

:usar_python
python "%~dp0auxiliar_ssss.py" --zerotier 192.168.158.12 %*
set "resultado=%errorlevel%"

:fin
echo.
pause
exit /b %resultado%
