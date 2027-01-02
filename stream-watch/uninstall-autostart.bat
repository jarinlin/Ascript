@echo off
schtasks /Delete /TN "StreamWatch" /F
echo 已删除自启任务
pause
