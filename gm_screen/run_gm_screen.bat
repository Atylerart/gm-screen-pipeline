@echo off
rem First run: creates a local Python environment and installs PySide6, zstandard and av.
cd /d "%~dp0"
if not exist .venv (
    py -3.13 -m venv .venv || py -3 -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip
    .venv\Scripts\python -m pip install -r requirements.txt
)
start "" .venv\Scripts\pythonw.exe gm_screen.py
