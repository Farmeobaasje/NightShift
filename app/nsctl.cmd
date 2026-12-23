@echo off
setlocal
where python.exe >nul 2>&1
if not errorlevel 1 (
  python.exe "%~dp0nsctl.py" %*
  exit /b %errorlevel%
)
py.exe -3 "%~dp0nsctl.py" %*
