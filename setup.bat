@echo off
setlocal
cd /d "%~dp0"
py -m venv .venv || exit /b 1
".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
".venv\Scripts\python.exe" -m battery_tracker --install-autostart || exit /b 1
echo.
echo Done. Battery Tracker will start automatically the next time you sign in.
echo To start it right now, double-click start.bat
pause
