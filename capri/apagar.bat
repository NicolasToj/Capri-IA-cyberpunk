@echo off
title Apagando Capri
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and ($_.CommandLine -like '*servidor.py*' -or $_.CommandLine -like '*capri.pyw*') }; if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; Write-Host '  Capri apagada.' } else { Write-Host '  Capri no estaba corriendo.' }"
timeout /t 3 >nul
