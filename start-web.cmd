@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" src\cli.py web --port 8765 --open
) else (
    python src\cli.py web --port 8765 --open
)
pause
