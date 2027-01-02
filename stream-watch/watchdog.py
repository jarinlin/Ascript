#!/usr/bin/env python3
"""Silent watchdog for StreamWatch watcher and API. pythonw, no console."""
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from runtime_lock import acquire as acquire_lock, is_held

BASE = Path(__file__).resolve().parent
STATUS = BASE / "watchdog_status.json"
STOP_FLAG = BASE / "watchdog.stop"
LOG = BASE / "watchdog.log"
WATCHDOG_MUTEX = "Local\\StreamWatchWatchdog"
WATCHER_MUTEX = "Local\\StreamWatchWatcher"
API_MUTEX = "Local\\StreamWatchAPI"
CHECK_EVERY = 3
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def pythonw():
    candidate = BASE / ".venv" / "Scripts" / "pythonw.exe"
    if candidate.exists():
        return str(candidate)
    return sys.executable.replace("python.exe", "pythonw.exe")


def start_child(script):
    err_path = BASE / (script + ".err.log")
    err_f = open(err_path, "a", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.Popen(
        [pythonw(), str(BASE / script)],
        cwd=str(BASE),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=err_f,
        env=env,
        creationflags=CREATE_NO_WINDOW,
    )
    proc._err_f = err_f
    log(f"started {script} pid={proc.pid}")
    return proc


def write_status(watcher_proc, api_proc):
    payload = {
        "watchdog_pid": os.getpid(),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "service_mode": "interactive-watchdog",
        "watcher_pid": watcher_proc.pid if watcher_proc and watcher_proc.poll() is None else None,
        "api_pid": api_proc.pid if api_proc and api_proc.poll() is None else None,
        "watcher_running": is_held(WATCHER_MUTEX),
        "api_running": is_held(API_MUTEX),
    }
    tmp = STATUS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS)


def ensure_child(proc, script, mutex):
    if is_held(mutex):
        return proc
    if proc is not None and proc.poll() is None:
        return proc
    if proc is not None:
        log(f"{script} exited code={proc.returncode}")
        err_f = getattr(proc, "_err_f", None)
        if err_f is not None:
            try:
                err_f.close()
            except OSError:
                pass
    return start_child(script)


def stop_child(proc, script):
    if proc is None or proc.poll() is not None:
        return
    log(f"stopping {script} pid={proc.pid}")
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()


def main():
    if not acquire_lock(WATCHDOG_MUTEX):
        log("watchdog already running, exit")
        return
    if STOP_FLAG.exists():
        try:
            STOP_FLAG.unlink()
        except OSError:
            pass
    log(f"watchdog start pid={os.getpid()}")
    watcher_proc = None
    api_proc = None
    try:
        while True:
            if STOP_FLAG.exists():
                log("stop flag seen")
                break
            watcher_proc = ensure_child(watcher_proc, "stream_watch.py", WATCHER_MUTEX)
            api_proc = ensure_child(api_proc, "api_server.py", API_MUTEX)
            write_status(watcher_proc, api_proc)
            time.sleep(CHECK_EVERY)
    except Exception:
        log("watchdog crash\n" + traceback.format_exc())
        raise
    finally:
        stop_child(watcher_proc, "stream_watch.py")
        stop_child(api_proc, "api_server.py")
        try:
            if STATUS.exists():
                STATUS.unlink()
        except OSError:
            pass
        log("watchdog exit")


if __name__ == "__main__":
    main()
