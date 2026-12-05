@echo off
cd /d "%~dp0"
title Karaoke Maker
rem Tudo dentro de um bloco: o cmd le o bloco inteiro antes de o executar,
rem por isso a atualizacao automatica pode substituir este ficheiro sem problemas.
(
  if not exist ".venv\karaoke-ok" (
    call "%~dp0instalar.bat" /auto
    if errorlevel 1 (
      pause
      exit /b 1
    )
  )
  ".venv\Scripts\python.exe" -m karaoke.updater
  ".venv\Scripts\python.exe" app.py %*
  if errorlevel 1 pause
  exit /b
)
