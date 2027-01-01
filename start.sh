#!/usr/bin/env bash
# Single-command start: sets up (if needed) and opens the local web UI.
set -euo pipefail
cd "$(dirname "$0")"
./setup.sh
./run.sh
