@echo off
rem Night Shift Mission Control: start de service (als die nog niet draait) en opent het venster.
setlocal
cd /d "%~dp0"
set "PYW="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "(Get-Content paths.json -Raw | ConvertFrom-Json).python"`) do set "PY=%%P"
if defined PY set "PYW=%PY:python.exe=pythonw.exe%"
if not defined PYW set "PYW=pythonw.exe"
start "" "%PYW%" "%~dp0nightshift_service.py" --open
