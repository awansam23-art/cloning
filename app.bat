@echo off
cd /d "%~dp0"
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "TEMP=%ROOT%\tmp"
set "TMP=%ROOT%\tmp"
if not exist "%ROOT%\venv\Scripts\pythonw.exe" (
  echo Not installed yet - run START.bat or install.bat first.
  pause & exit /b 1
)
start "" "%ROOT%\venv\Scripts\pythonw.exe" "%ROOT%\app.py"
