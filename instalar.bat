@echo off
title Instalando Capricorn
cd /d "%~dp0"

echo.
echo  ===== Instalando Capricorn =====
echo.

python --version >nul 2>&1
if errorlevel 1 (
  echo  [X] No encuentro Python.
  echo      Instalalo desde https://www.python.org/downloads/
  echo      y marca la casilla "Add python.exe to PATH".
  pause
  exit /b 1
)

ollama --version >nul 2>&1
if errorlevel 1 (
  echo  [X] No encuentro Ollama.
  echo      Instalalo desde https://ollama.com/download y vuelve a abrir este archivo.
  pause
  exit /b 1
)

echo  [1/4] Creando entorno de Python...
if not exist venv python -m venv venv
call venv\Scripts\activate.bat

echo  [2/4] Instalando librerias...
python -m pip install --upgrade pip -q
pip install -r requirements.txt -q
if errorlevel 1 (
  echo  [X] Fallo la instalacion de librerias. Revisa tu internet y vuelve a intentar.
  pause
  exit /b 1
)

echo  [3/4] Preparando configuracion...
if not exist .env copy .env.example .env >nul

echo  [4/4] Descargando cerebro y memoria (unos 5 GB, puede tardar)...
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
ollama pull qwen2.5vl:3b

echo.
echo  ===== Listo. Abriendo Capri... =====
echo  Busca su icono junto al reloj. Clic derecho para el menu.
wscript.exe "%~dp0Capri.vbs"
echo.
pause
