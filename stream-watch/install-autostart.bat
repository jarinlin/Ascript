@echo off
cd /d %~dp0
schtasks /Create /TN "StreamWatch" /TR "\"%~dp0.venv\Scripts\pythonw.exe\" \"%~dp0stream_watch.py\"" /SC ONLOGON /RL LIMITED /F
echo 已创建开机自启计划任务 StreamWatch（登录后自动运行，无窗口）
pause
