@echo off
cd /d "%~dp0"
call venv\Scripts\activate
python -m unittest discover -s tests -t . -p "test_*.py"
pause
