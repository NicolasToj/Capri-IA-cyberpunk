@echo off
title Actualizando Capri
cd /d "%~dp0"

if not exist venv (
  echo  Primero ejecuta instalar.bat
  pause
  exit /b 1
)

echo  Apagando Capri si estaba despierta...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and ($_.CommandLine -like '*servidor.py*' -or $_.CommandLine -like '*capri.pyw*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"

echo  Instalando librerias nuevas...
call venv\Scripts\activate.bat
pip install -r requirements.txt -q
if errorlevel 1 (
  echo  [X] Fallo la instalacion. Revisa tu internet y vuelve a intentar.
  pause
  exit /b 1
)

echo.
echo  Listo. Abriendo Capri...
wscript.exe "%~dp0Capri.vbs"
timeout /t 3 >nul
