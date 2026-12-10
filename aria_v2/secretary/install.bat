@echo off
cd /d "%~dp0"
echo === Aria setup ===
if not exist venv (
  py -3 -m venv venv || python -m venv venv
)
call venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
if not exist .env copy .env.example .env
if not exist providers.json copy providers.example.json providers.json
echo.
echo Next: open .env in Notepad, add at least one free API key, then run:  run_aria.bat
echo To test your AI providers first:  venv\Scripts\python main.py --check-providers
pause
