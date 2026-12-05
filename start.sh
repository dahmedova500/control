#!/bin/bash
cd "$(dirname "$0")"
set -e
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt
echo
echo "Откройте в браузере: http://127.0.0.1:8080"
echo "Чтобы остановить программу, закройте это окно или нажмите Ctrl+C"
echo
if command -v open >/dev/null; then
  (sleep 1; open "http://127.0.0.1:8080") &
fi
.venv/bin/python run.py
