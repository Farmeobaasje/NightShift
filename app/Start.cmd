@echo off
setlocal
cd /d "%~dp0"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" (
  start "" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" "%~dp0control_center.pyw" %*
  exit /b 0
)
where pythonw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pythonw.exe "%~dp0control_center.pyw" %*
  exit /b 0
)
where pyw.exe >nul 2>&1
if not errorlevel 1 (
  start "" pyw.exe -3 "%~dp0control_center.pyw" %*
  exit /b 0
)
where python.exe >nul 2>&1
if not errorlevel 1 (
  python.exe "%~dp0control_center.pyw" %*
  exit /b %errorlevel%
)
echo Python 3 niet gevonden. Gebruik de bestaande Python 3.12 installatie.
pause
