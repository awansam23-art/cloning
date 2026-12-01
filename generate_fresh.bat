@echo off
setlocal EnableExtensions
title Chatterbox Turbo - Generate (fresh)
cd /d "%~dp0"
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "TEMP=%ROOT%\tmp"
set "TMP=%ROOT%\tmp"
set "HF_HOME=%ROOT%\cache\hf"
set "TORCH_HOME=%ROOT%\cache\torch"
set "HF_HUB_DISABLE_TELEMETRY=1"
set "NUMBA_CACHE_DIR=%ROOT%\cache\numba"

if not exist "%ROOT%\venv\Scripts\python.exe" (
  echo Not installed yet - run START.bat or install.bat first.
  pause & exit /b 1
)

rem Drag a .txt file onto this .bat, otherwise script.txt is used
if "%~1"=="" (
  "%ROOT%\venv\Scripts\python.exe" "%ROOT%\generate.py" "%ROOT%\script.txt" --fresh
) else (
  "%ROOT%\venv\Scripts\python.exe" "%ROOT%\generate.py" "%~1" --fresh
)
pause
