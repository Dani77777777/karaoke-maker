@echo off
setlocal
cd /d "%~dp0"
title Karaoke Maker - instalacao

rem Encontra o Python 3.12 (a versao testada); se nao houver, instala-o com o winget, ao lado de outros.
set "PY="
call :procurar
if not defined PY (
  echo A instalar o Python 3.12, pode demorar uns minutos...
  winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
  call :procurar
)
if not defined PY (
  echo.
  echo Nao foi possivel instalar o Python automaticamente.
  echo Instala o Python 3.12 a partir de https://www.python.org/downloads/ e abre este ficheiro outra vez.
  pause
  exit /b 1
)

rem O resto da instalacao e feito em Python: instalar.py
%PY% instalar.py
set "CODIGO=%ERRORLEVEL%"
if /i not "%~1"=="/auto" pause
exit /b %CODIGO%

:procurar
if not defined PY py -3.12 -c "import sys" >nul 2>nul && set "PY=py -3.12"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>nul && set "PY=python"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
exit /b 0
