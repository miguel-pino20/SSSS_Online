@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
    call "%~dp0Configurar-ZeroTier-Windows.bat"
    exit /b
)
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 goto usar_py
python -c "import sys" >nul 2>&1
if not errorlevel 1 goto usar_python
echo Se necesita Python 3.8 o posterior.
set "resultado=1"
goto fin

:usar_py
py -3 "%~dp0auxiliar_ssss.py" %*
set "resultado=%errorlevel%"
goto fin

:usar_python
python "%~dp0auxiliar_ssss.py" %*
set "resultado=%errorlevel%"

:fin
echo.
pause
exit /b %resultado%
