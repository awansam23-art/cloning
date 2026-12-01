@echo off
title Restart Voice Queue
cd /d "%~dp0"
echo Stopping Voice Queue (and any script it is generating)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ps = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine -like '*chatterbox*' -and ($_.CommandLine -like '*app.py*' -or $_.CommandLine -like '*generate.py*' -or $_.CommandLine -like '*multiprocessing*') }; foreach ($p in $ps) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; Write-Host ('Stopped ' + @($ps).Count + ' process(es).')"
timeout /t 2 /nobreak >nul
echo Starting Voice Queue...
call "%~dp0app.bat"
