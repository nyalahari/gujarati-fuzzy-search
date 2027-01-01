@echo off
REM Start the local web UI at http://localhost:8000
cd /d "%~dp0"

if not exist .venv\Scripts\python.exe (
  echo First-time setup needed...
  call setup.bat
)
if not exist data\index.sqlite (
  echo Building search index...
  .venv\Scripts\python.exe build_index.py
)

echo Starting local search UI at http://localhost:8000
.venv\Scripts\python.exe app.py
pause
