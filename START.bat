@echo off
setlocal
title Voice Queue
cd /d "%~dp0"
if not exist "%~dp0installed.ok" (
  echo First run: installing everything Voice Queue needs.
  echo This downloads about 7 GB and can take 20-60 minutes.
  echo.
  call "%~dp0install.bat" nopause
  if not exist "%~dp0installed.ok" (
    echo.
    echo Install did not finish - see the messages above, then run START.bat again.
    pause
    exit /b 1
  )
)
call "%~dp0app.bat"
