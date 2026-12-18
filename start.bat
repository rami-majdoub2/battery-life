@echo off
rem Start Battery Tracker in the background (no console window).
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Battery Tracker is not set up yet. Run setup.bat first.
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run.pyw"
