@echo off
REM One-time setup for Windows. Double-click this file.
cd /d "%~dp0"

echo == Gujarati Fuzzy Search: setup ==
if not exist .venv\Scripts\python.exe (
  echo 1/3 Creating local Python environment (.venv)...
  py -3 -m venv .venv
) else (
  echo 1/3 Using existing .venv
)

echo 2/3 Installing pinned open-source libraries...
.venv\Scripts\python.exe -m pip install --quiet --upgrade pip
.venv\Scripts\python.exe -m pip install --quiet -r requirements.txt

echo 3/3 Building the local search index...
.venv\Scripts\python.exe build_index.py

echo.
echo Setup complete. Start the web UI with: run.bat
pause
