#!/usr/bin/env bash
# HydroVision one-command setup (Linux/macOS). Requires Python 3.11/3.12.
set -e
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
python scripts/apply_migrations.py
python -m database.seed
echo
echo "Setup complete. Start the app with:  source venv/bin/activate && python app.py"
echo "Then open http://127.0.0.1:5000"
