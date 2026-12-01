@echo off
setlocal EnableExtensions
title Voice Queue - Install
cd /d "%~dp0"
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"

rem ---- Everything is installed inside this folder (nothing goes to C:\Users) ----
set "TEMP=%ROOT%\tmp"
set "TMP=%ROOT%\tmp"
set "UV_CACHE_DIR=%ROOT%\cache\uv"
set "UV_PYTHON_INSTALL_DIR=%ROOT%\python"
set "UV_NATIVE_TLS=1"
set "UV_HTTP_TIMEOUT=600"
set "PIP_CACHE_DIR=%ROOT%\cache\pip"
set "HF_HOME=%ROOT%\cache\hf"
set "TORCH_HOME=%ROOT%\cache\torch"
set "NUMBA_CACHE_DIR=%ROOT%\cache\numba"
set "PS=powershell -NoProfile -ExecutionPolicy Bypass -Command"

for %%D in (tmp cache cache\uv cache\hf cache\pip cache\torch cache\whisper cache\numba uv voice output) do if not exist "%ROOT%\%%D" mkdir "%ROOT%\%%D"
if exist "%ROOT%\installed.ok" del "%ROOT%\installed.ok"

echo ==========================================================
echo  Voice Queue installer
echo  Installs into: %ROOT%
echo  Needs about 7 GB of disk space and an internet connection.
echo ==========================================================

echo.
echo [1/7] Downloading uv (Python manager)...
set "UV=%ROOT%\uv\uv.exe"
if not exist "%UV%" (
  %PS% "[Net.ServicePointManager]::SecurityProtocol='Tls12'; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile '%ROOT%\tmp\uv.zip'; Expand-Archive -Force '%ROOT%\tmp\uv.zip' '%ROOT%\uv'"
)
if not exist "%UV%" (
  echo ERROR: could not download uv. Check your internet connection and run install.bat again.
  pause & exit /b 1
)

echo.
echo [2/7] Downloading ffmpeg (for MP3 output and speed changes)...
if not exist "%ROOT%\ffmpeg.exe" (
  %PS% "[Net.ServicePointManager]::SecurityProtocol='Tls12'; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip' -OutFile '%ROOT%\tmp\ffmpeg.zip'; Expand-Archive -Force '%ROOT%\tmp\ffmpeg.zip' '%ROOT%\tmp\ffmpeg'; Get-ChildItem '%ROOT%\tmp\ffmpeg' -Recurse -Filter ffmpeg.exe | Select-Object -First 1 | Copy-Item -Destination '%ROOT%\ffmpeg.exe'"
)
if not exist "%ROOT%\ffmpeg.exe" (
  echo WARNING: ffmpeg download failed. Audio will still be made as WAV, but no MP3 or speed change.
  echo          You can put ffmpeg.exe in this folder yourself later.
)

echo.
echo [3/7] Python 3.11 environment...
if not exist "%ROOT%\venv\Scripts\python.exe" (
  "%UV%" venv "%ROOT%\venv" --python 3.11
)
if not exist "%ROOT%\venv\Scripts\python.exe" (
  echo ERROR: could not create the Python environment.
  pause & exit /b 1
)
set "PY=%ROOT%\venv\Scripts\python.exe"

echo.
echo [4/7] PyTorch...
set "TORCH_INDEX=https://download.pytorch.org/whl/cpu"
set "GPU=no"
nvidia-smi -L >nul 2>&1 && set "GPU=yes"
if "%GPU%"=="yes" (
  set "TORCH_INDEX=https://download.pytorch.org/whl/cu124"
  echo NVIDIA GPU found - installing the GPU version ^(about 2.5 GB^)...
) else (
  echo No NVIDIA GPU found - installing the CPU version. It works, but generation will be MUCH slower.
)
"%UV%" pip install --python "%PY%" torch==2.6.0 torchaudio==2.6.0 --index-url %TORCH_INDEX%
if errorlevel 1 (
  echo ERROR: PyTorch install failed. Run install.bat again - finished downloads are kept.
  pause & exit /b 1
)

echo.
echo [5/7] Chatterbox Turbo + Whisper...
"%UV%" pip install --python "%PY%" chatterbox-tts==0.1.7 --no-deps
if errorlevel 1 ( echo ERROR: chatterbox install failed. & pause & exit /b 1 )
"%UV%" pip install --python "%PY%" "numpy>=1.24,<2" librosa==0.11.0 s3tokenizer transformers==5.2.0 diffusers==0.29.0 resemble-perth conformer==0.3.2 safetensors==0.5.3 pyloudnorm omegaconf openai-whisper truststore scipy soundfile "setuptools<81" pyyaml
if errorlevel 1 ( echo ERROR: installing dependencies failed. & pause & exit /b 1 )

rem keep the GPU build of torch if another package replaced it
if "%GPU%"=="yes" (
  "%PY%" -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)"
  if errorlevel 1 (
    echo Re-installing the GPU version of PyTorch...
    "%UV%" pip install --python "%PY%" --reinstall torch==2.6.0 torchaudio==2.6.0 --index-url %TORCH_INDEX%
  )
)
"%PY%" -c "import perth,sys; sys.exit(0 if perth.PerthImplicitWatermarker else 1)"
if errorlevel 1 ( echo ERROR: the Chatterbox watermark module did not load. & pause & exit /b 1 )

echo.
echo [6/7] Downloading models (about 5 GB the first time)...
"%PY%" "%ROOT%\prefetch.py"
if errorlevel 3 (
  echo.
  echo A free Hugging Face login is needed to download the voice model.
  call "%ROOT%\hf_login.bat" nopause
  "%PY%" "%ROOT%\prefetch.py"
)
if errorlevel 1 (
  echo ERROR: model download failed. Run install.bat again - finished downloads are kept.
  pause & exit /b 1
)

echo.
echo [7/7] Quick test...
"%PY%" "%ROOT%\generate.py" --test
if errorlevel 1 (
  echo ERROR: the test failed. The full error is in output\error_log.txt
  pause & exit /b 1
)

echo ok> "%ROOT%\installed.ok"
echo.
echo ==========================================================
echo  Install complete!  Test audio: output\test.wav
echo  Next: put a 10-20 second voice sample in the voice folder,
echo        then double-click START.bat
echo ==========================================================
if not "%~1"=="nopause" pause
