@echo off
title Instalando voz y oidos de Capri
cd /d "%~dp0"

if not exist venv (
  echo  Primero ejecuta instalar.bat
  pause
  exit /b 1
)

echo.
echo  ===== Voz y oidos de Capri =====
echo.
echo  Su voz usa el modelo XTTS v2 de Coqui, con licencia CPML:
echo    - Uso personal y privado: SI
echo    - Uso comercial (vender o monetizar contenido con su voz): NO
echo  Mas info: https://coqui.ai/cpml
echo.
choice /c SN /m "  Aceptas estas condiciones"
if errorlevel 2 (
  echo  Instalacion cancelada.
  pause
  exit /b 1
)

echo.
echo  [1/5] Apagando Capri si estaba despierta...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and ($_.CommandLine -like '*servidor.py*' -or $_.CommandLine -like '*capri.pyw*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
call venv\Scripts\activate.bat
python -m pip install --upgrade pip -q

echo  [2/5] Instalando PyTorch para tu GPU NVIDIA (unos 2.5 GB, paciencia)...
pip install torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
if errorlevel 1 (
  echo  [X] Fallo PyTorch. Revisa tu internet y vuelve a intentar.
  pause
  exit /b 1
)

echo  [3/5] Instalando voz y oidos...
pip install -r requirements_voz.txt
if errorlevel 1 (
  echo  [X] Fallo la instalacion. Mandale captura de esta ventana a Claude.
  pause
  exit /b 1
)
if not exist datos mkdir datos
echo Licencia CPML de XTTS aceptada el %date% %time%> datos\xtts_licencia_aceptada.txt

echo  [4/5] Descargando su voz (unos 2 GB) y sus oidos (unos 500 MB)...
python voz.py --descargar
if errorlevel 1 (
  echo  [X] No pude cargar la voz. Mandale captura de esta ventana a Claude.
  pause
  exit /b 1
)
python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8'); print('Oidos listos.')"

echo  [5/5] Tus dispositivos de audio:
echo.
python voz.py --dispositivos
echo.
echo  ===== Listo =====
echo  Ahora va a decir una frase con cada emocion, para que la escuches.
echo.
python voz.py --probar
echo.
echo  Abriendo Capri... Mantén F9 para hablarle.
wscript.exe "%~dp0Capri.vbs"
pause
