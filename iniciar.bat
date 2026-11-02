@echo off
title Capricorn
cd /d "%~dp0"

if not exist venv (
  echo  Primero ejecuta instalar.bat
  pause
  exit /b 1
)

call venv\Scripts\activate.bat
python servidor.py
pause
