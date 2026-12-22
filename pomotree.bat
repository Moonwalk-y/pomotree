@echo off
rem PomoTree launcher — starts the app without a console window
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" "app.py"
