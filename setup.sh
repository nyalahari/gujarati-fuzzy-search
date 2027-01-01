#!/usr/bin/env bash
# One-time setup for macOS / Linux. Run:  ./setup.sh
set -euo pipefail
cd "$(dirname "$0")"

PY=python3
command -v "$PY" >/dev/null 2>&1 || PY=python

echo "== Gujarati Fuzzy Search: setup =="
if [ ! -d .venv ]; then
  echo "1/3 Creating local Python environment (.venv)..."
  "$PY" -m venv .venv
else
  echo "1/3 Using existing .venv"
fi

echo "2/3 Installing pinned open-source libraries..."
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt

echo "3/3 Building the local search index..."
.venv/bin/python build_index.py

echo ""
echo "Setup complete. Start the web UI with:  ./run.sh"
