@echo off
REM Windows: ডাবল-ক্লিক করুন
cd /d "%~dp0"
if not exist .venv ( python -m venv .venv )
call .venv\Scripts\activate.bat
if not exist .env ( python setup_wizard.py )
if errorlevel 1 ( pause & exit /b 1 )
pip install -q -r requirements.txt
python check_env.py
if errorlevel 1 ( pause & exit /b 1 )
python main.py
pause
