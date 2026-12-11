@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment .venv tidak ditemukan. Jalankan setup Fase 0 terlebih dahulu.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" cli.py serve --port 8766 --open
