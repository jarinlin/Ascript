@echo off
cd /d %~dp0
if not exist .venv (
  py -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install playwright
  .venv\Scripts\python -m playwright install chromium
)
.venv\Scripts\python stream_watch.py
pause
