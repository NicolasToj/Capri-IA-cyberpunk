@echo off
title Instalando la voz ligera de Capri
cd /d "%~dp0"

if not exist venv (
  echo  Primero ejecuta instalar.bat
  pause
  exit /b 1
)

echo.
echo  ===== Voz ligera de Capri (Kokoro + tu modelo RVC) =====
echo.
echo  [1/4] Apagando Capri si estaba despierta...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and ($_.CommandLine -like '*servidor.py*' -or $_.CommandLine -like '*capri.pyw*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
call venv\Scripts\activate.bat

python -c "import torch" >nul 2>&1
if errorlevel 1 (
  echo  [2/4] Instalando PyTorch para tu GPU, unos 2.5 GB...
  pip install torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
) else (
  echo  [2/4] PyTorch ya estaba instalado.
)

echo  [3/4] Instalando Kokoro y RVC...
pip install -r requirements_ligera.txt
if errorlevel 1 goto error
pip install infer-rvc-python==1.3.1 --no-deps
if errorlevel 1 goto error

echo  [4/4] Descargando Kokoro y el detector de tono (unos 400 MB) y probando...
python voz.py --ligera --probar
if errorlevel 1 goto error

echo.
echo  ===== Listo =====
echo  Abriendo Capri... En el menu del icono: Tipo de voz.
wscript.exe "%~dp0Capri.vbs"
pause
exit /b 0

:error
echo.
echo  [X] Algo fallo. Mandale captura de esta ventana a Claude.
pause
exit /b 1
