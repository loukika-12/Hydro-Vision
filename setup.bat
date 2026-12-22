@echo off
REM HydroVision one-command setup (Windows). Requires Python 3.11/3.12 on PATH as `py -3.12` or `python`.
set PY=python
py -3.12 --version >nul 2>&1 && set PY=py -3.12
%PY% -m venv venv
call venv\Scripts\activate
python -m pip install -r requirements.txt
if not exist .env copy .env.example .env
python scripts\apply_migrations.py
python -m database.seed
echo.
echo Setup complete. Start the app with:  venv\Scripts\activate ^& python app.py
echo Then open http://127.0.0.1:5000
