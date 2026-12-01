@echo off
setlocal EnableExtensions EnableDelayedExpansion
title Speed up audio
set "FF=%~dp0ffmpeg.exe"
if not exist "%FF%" set "FF=E:\auto-video-aligner\node_modules\ffmpeg-static\ffmpeg.exe"
if not exist "%FF%" ( echo ffmpeg.exe not found - run install.bat or put ffmpeg.exe in this folder. & pause & exit /b 1 )
if "%~1"=="" (
  echo Drag one or more MP3/WAV files onto this .bat file.
  pause & exit /b 1
)
set "SPD="
set /p "SPD=Speed? (1.1 = 10%% faster, 1.2 = 20%% faster) [Enter = 1.15]: "
if "!SPD!"=="" set "SPD=1.15"
:loop
if "%~1"=="" goto done
echo %~nx1 ...
"%FF%" -y -loglevel error -i "%~1" -filter:a "atempo=!SPD!" "%~dpn1_!SPD!x%~x1"
if errorlevel 1 ( echo   ERROR ) else ( echo   made: %~n1_!SPD!x%~x1 )
shift
goto loop
:done
echo.
echo Done. The original file is unchanged; the new file is in the same folder.
pause
