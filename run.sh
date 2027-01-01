#!/usr/bin/env bash
# Start the local web UI at http://localhost:8000  (Ctrl+C to stop)
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f .venv/bin/python ]; then
  echo "First-time setup needed..."
  ./setup.sh
fi
if [ ! -f data/index.sqlite ]; then
  echo "Building search index..."
  .venv/bin/python build_index.py
fi

echo "Starting local search UI at http://localhost:8000"
exec .venv/bin/python app.py
