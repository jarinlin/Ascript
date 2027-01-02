@echo off
cd /d %~dp0
.venv\Scripts\python stream_watch.py --test-tg
.venv\Scripts\python stream_watch.py --once
pause
