#!/usr/bin/env bash
# Linux / Debian / Android Termux
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
if [ ! -f .env ]; then python setup_wizard.py; fi
pip install -q -r requirements.txt
python check_env.py
exec python main.py
