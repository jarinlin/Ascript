@echo off
cd /d %~dp0
.venv\Scripts\python.exe service_ctl.py uninstall
