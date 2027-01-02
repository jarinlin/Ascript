#!/usr/bin/env python3
"""Install, start, stop, restart and inspect the StreamWatch watchdog."""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from runtime_lock import is_held

BASE = Path(__file__).resolve().parent
TASK_NAME = "StreamWatchWatchdog"
OLD_TASKS = ("StreamWatch", "StreamWatchAPI")
STOP_FLAG = BASE / "watchdog.stop"
WATCHDOG_MUTEX = "Local\\StreamWatchWatchdog"
WATCHER_MUTEX = "Local\\StreamWatchWatcher"
API_MUTEX = "Local\\StreamWatchAPI"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def pythonw():
    candidate = BASE / ".venv" / "Scripts" / "pythonw.exe"
    if candidate.exists():
        return str(candidate)
    return sys.executable.replace("python.exe", "pythonw.exe")


def run(cmd):
    return subprocess.run(
        cmd, cwd=str(BASE), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=CREATE_NO_WINDOW, text=True, encoding="utf-8", errors="replace",
    )


def task_xml():
    user = os.environ.get("USERNAME") or ""
    command = pythonw()
    args = f'"{BASE / "watchdog.py"}"'
    work = str(BASE)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>StreamWatch silent watchdog</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user}</UserId>
    </LogonTrigger>
    <TimeTrigger>
      <Repetition>
        <Interval>PT5M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2027-01-02T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{args}</Arguments>
      <WorkingDirectory>{work}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def delete_task(name):
    run(["schtasks", "/Delete", "/TN", name, "/F"])


def install():
    for name in OLD_TASKS:
        run(["schtasks", "/End", "/TN", name])
        delete_task(name)
    xml_path = BASE / "watchdog_task.xml"
    xml_path.write_text(task_xml(), encoding="utf-16")
    result = run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml_path), "/F"])
    try:
        xml_path.unlink()
    except OSError:
        pass
    if result.returncode != 0:
        raise SystemExit(result.stdout or "failed to create watchdog task")
    print(result.stdout.strip() or f"created {TASK_NAME}")
    start()


def start():
    if STOP_FLAG.exists():
        STOP_FLAG.unlink()
    if is_held(WATCHDOG_MUTEX):
        print("watchdog already running")
        return
    started = run(["schtasks", "/Run", "/TN", TASK_NAME])
    if started.returncode != 0:
        subprocess.Popen(
            [pythonw(), str(BASE / "watchdog.py")],
            cwd=str(BASE),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
    deadline = time.time() + 15
    while time.time() < deadline:
        if is_held(WATCHDOG_MUTEX):
            print("watchdog started")
            return
        time.sleep(0.4)
    raise SystemExit("watchdog did not start")


def _kill_leftovers():
    ps = (
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.CommandLine -match 'stream-watch\\\\(watchdog\\.py|stream_watch\\.py|api_server\\.py)' } | "
        "Select-Object -ExpandProperty ProcessId"
    )
    result = run(["powershell", "-NoProfile", "-Command", ps])
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if line.isdigit():
            run(["taskkill", "/PID", line, "/F"])


def stop():
    STOP_FLAG.write_text("stop\n", encoding="utf-8")
    run(["schtasks", "/End", "/TN", TASK_NAME])
    deadline = time.time() + 12
    while time.time() < deadline:
        if not is_held(WATCHDOG_MUTEX) and not is_held(WATCHER_MUTEX) and not is_held(API_MUTEX):
            print("stopped")
            return
        time.sleep(0.4)
    _kill_leftovers()
    deadline = time.time() + 8
    while time.time() < deadline:
        if not is_held(WATCHDOG_MUTEX) and not is_held(WATCHER_MUTEX) and not is_held(API_MUTEX):
            print("stopped")
            return
        time.sleep(0.4)
    print("stop requested")


def status():
    print(f"watchdog={'running' if is_held(WATCHDOG_MUTEX) else 'stopped'}")
    print(f"watcher={'running' if is_held(WATCHER_MUTEX) else 'stopped'}")
    print(f"api={'running' if is_held(API_MUTEX) else 'stopped'}")
    query = run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"])
    print(query.stdout.strip() or "task missing")


def uninstall():
    stop()
    delete_task(TASK_NAME)
    for name in OLD_TASKS:
        delete_task(name)
    print("uninstalled")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("install", "start", "stop", "restart", "status", "uninstall"))
    args = ap.parse_args()
    if args.action == "install":
        install()
    elif args.action == "start":
        start()
    elif args.action == "stop":
        stop()
    elif args.action == "restart":
        stop()
        start()
    elif args.action == "status":
        status()
    elif args.action == "uninstall":
        uninstall()


if __name__ == "__main__":
    main()
