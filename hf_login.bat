@echo off
setlocal
title Voice Queue - Hugging Face login
cd /d "%~dp0"
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "TEMP=%ROOT%\tmp"
set "TMP=%ROOT%\tmp"
set "HF_HOME=%ROOT%\cache\hf"
"%ROOT%\venv\Scripts\python.exe" "%ROOT%\hf_login.py"
if "%~1"=="" pause
