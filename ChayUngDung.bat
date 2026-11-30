@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\streamlit.exe" (
    echo Chua tim thay moi truong .venv.
    echo Xem README.md de cai dat Python va thu vien lan dau.
    pause
    exit /b 1
)

".venv\Scripts\streamlit.exe" run app.py
if errorlevel 1 pause
