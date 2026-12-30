@echo off
cd /d "%~dp0"
rem Prefer the companion server (adds paste-a-link downloads to the web app); fall back to the plain static server.
where py >nul 2>&1
if not errorlevel 1 (py -3 "%~dp0linkserve.py" & exit /b)
python --version >nul 2>&1
if not errorlevel 1 (python "%~dp0linkserve.py" & exit /b)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0serve.ps1"
