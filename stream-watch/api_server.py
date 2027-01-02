#!/usr/bin/env python3
"""Authenticated management API for StreamWatch. Python stdlib only."""
import base64
import hmac
import json
import logging
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
import traceback
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

BASE = Path(__file__).resolve().parent
WATCHLIST = BASE / "watchlist.json"
DAILY = BASE / "notified_today.json"
LIVE_CACHE = BASE / "live_cache.json"
TOKEN_FILE = BASE / ".api_token"
PORT = 18082
HOSTS = ("127.0.0.1", "100.127.202.63")
TZ = timezone(timedelta(hours=8))
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WATCH_LOCK = threading.RLock()
DAILY_LOCK = threading.RLock()
CHECK_LOCK = threading.Lock()
STATUS_LOCK = threading.Lock()
STATUS_TTL = 10
MAX_BODY = 64 * 1024
_STATUS_CACHE = {"task_state": "Unknown", "watcher_running": False, "ts": 0.0}
_STATUS_REFRESHING = False

logging.basicConfig(
    filename=str(BASE / "api.log"),
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    encoding="utf-8",
)


def ensure_token():
    try:
        fd = os.open(str(TOKEN_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(secrets.token_hex(32))
    token = TOKEN_FILE.read_text(encoding="utf-8-sig").strip()
    if not token:
        raise RuntimeError("API token file is empty")
    return token


def redact(text):
    values = []
    for filename in (".api_token", ".tg_token", ".browser_pass.json"):
        p = BASE / filename
        try:
            raw = p.read_text(encoding="utf-8-sig").strip()
        except FileNotFoundError:
            continue
        if filename == ".browser_pass.json":
            try:
                value = json.loads(raw).get("pass", "")
                if isinstance(value, str) and value:
                    values.append(value)
            except (ValueError, AttributeError):
                pass
        elif raw:
            values.append(raw)
    for value in values:
        text = text.replace(value, "[REDACTED]")
    return text


def log_error(message):
    try:
        logging.error("%s", redact(message))
    except Exception:
        logging.error("An error occurred; details withheld because redaction failed")


class APIError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        super().__init__(message)


def read_json(path):
    last = None
    for attempt in range(10):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (PermissionError, json.JSONDecodeError) as e:
            last = e
            if attempt < 9:
                time.sleep(0.05)
    raise last


def write_json(path, data):
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.05)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def load_watchlist():
    with WATCH_LOCK:
        return read_json(WATCHLIST)


def load_daily():
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    with DAILY_LOCK:
        if not DAILY.exists():
            return {"date": today, "twitch": [], "rplay": []}
        data = read_json(DAILY)
    date = data.get("date", "")
    if date != today:
        return {"date": "" if date == "" else today, "twitch": [], "rplay": []}
    return {"date": date, "twitch": data.get("twitch", []), "rplay": data.get("rplay", [])}


def tail_logs(lines):
    path = BASE / "watch.log"
    if not path.exists():
        return []
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        chunks = []
        count = 0
        while pos > 0 and count <= lines:
            size = min(8192, pos)
            pos -= size
            f.seek(pos)
            chunk = f.read(size)
            chunks.append(chunk)
            count += chunk.count(b"\n")
    text = b"".join(reversed(chunks)).decode("utf-8", "replace")
    return [redact(line) for line in text.splitlines()[-lines:]]


def _query_runtime_status():
    if os.name != "nt":
        return "Unknown", False
    script = r"""
$ErrorActionPreference = 'Stop'
$state = 'Unknown'
try { $state = [string](Get-ScheduledTask -TaskName 'StreamWatch' -ErrorAction Stop).State } catch {}
$running = $false
$ps = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'")
foreach ($p in $ps) {
  if ($p.CommandLine -and $p.CommandLine -match 'stream_watch\.py' -and $p.CommandLine -notmatch '--once|--test-tg') {
    $running = $true
  }
}
@{task_state=$state; watcher_running=$running} | ConvertTo-Json -Compress
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=10, creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            raise RuntimeError("Windows status query failed")
        data = json.loads(result.stdout.decode("utf-8-sig", "replace"))
        return str(data.get("task_state") or "Unknown"), bool(data.get("watcher_running"))
    except Exception as e:
        log_error("Status query failed: " + type(e).__name__)
        return "Unknown", False


def refresh_runtime_status():
    global _STATUS_REFRESHING
    with STATUS_LOCK:
        if _STATUS_REFRESHING:
            return _STATUS_CACHE["task_state"], _STATUS_CACHE["watcher_running"]
        _STATUS_REFRESHING = True
    try:
        task_state, running = _query_runtime_status()
        with STATUS_LOCK:
            _STATUS_CACHE["task_state"] = task_state
            _STATUS_CACHE["watcher_running"] = running
            _STATUS_CACHE["ts"] = time.time()
        return task_state, running
    finally:
        with STATUS_LOCK:
            _STATUS_REFRESHING = False


def runtime_status():
    now = time.time()
    with STATUS_LOCK:
        age = now - _STATUS_CACHE["ts"]
        if _STATUS_CACHE["ts"] and age < STATUS_TTL:
            return _STATUS_CACHE["task_state"], _STATUS_CACHE["watcher_running"]
        stale = (_STATUS_CACHE["task_state"], _STATUS_CACHE["watcher_running"], _STATUS_CACHE["ts"])
    if stale[2]:
        threading.Thread(target=refresh_runtime_status, name="status-refresh", daemon=True).start()
        return stale[0], stale[1]
    return refresh_runtime_status()


def _status_refresher():
    while True:
        try:
            refresh_runtime_status()
        except Exception:
            log_error("Background status refresh failed")
        time.sleep(STATUS_TTL)



def get_live_cache():
    if not LIVE_CACHE.exists():
        return {
            "ok": True,
            "cached": True,
            "cached_at": "",
            "rplay_ok": False,
            "twitch_ok": False,
            "rplay": [],
            "twitch": [],
        }
    data = read_json(LIVE_CACHE)
    if not isinstance(data, dict):
        data = {}
    return {
        "ok": True,
        "cached": True,
        "cached_at": data.get("cached_at") or "",
        "rplay_ok": bool(data.get("rplay_ok")),
        "twitch_ok": bool(data.get("twitch_ok")),
        "rplay": data.get("rplay") or [],
        "twitch": data.get("twitch") or [],
    }


def get_status():
    task_state, running = runtime_status()
    now = datetime.now(TZ)
    minutes = now.hour * 60 + now.minute
    with WATCH_LOCK:
        watch = load_watchlist()
        counts = {k: len(watch[k]) for k in ("rplay", "twitch")}
    daily = load_daily()
    last = tail_logs(1)
    return {
        "ok": True,
        "server_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "Asia/Shanghai",
        "window": "20:45-23:30",
        "in_window": 20 * 60 + 45 <= minutes < 23 * 60 + 30,
        "task_state": task_state,
        "watcher_running": running,
        "watchlist_counts": counts,
        "notified_today": {
            "date": daily["date"],
            "rplay_count": len(daily["rplay"]),
            "twitch_count": len(daily["twitch"]),
        },
        "last_log": last[-1] if last else "",
    }


def text_field(body, key, required=True):
    value = body.get(key)
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise APIError(400, f"{key} must be a non-empty string" if required else f"{key} must be a string")
    value = value.strip()
    if required and not value:
        raise APIError(400, f"{key} is required")
    if len(value) > 2048:
        raise APIError(400, f"{key} is too long")
    return value


def parse_rplay(value):
    if re.match(r"^(?:https?://)?(?:www\.|m\.)?rplay\.live(?:/|$)", value, re.I):
        try:
            u = urlsplit(value if re.match(r"^https?://", value, re.I) else "https://" + value)
            match = re.fullmatch(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?live/([^/]+)/?", u.path, re.I)
        except ValueError:
            raise APIError(400, "invalid rplay URL")
        if not match:
            raise APIError(400, "invalid rplay URL; expected https://rplay.live/live/<oid>")
        value = unquote(match.group(1)).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise APIError(400, "invalid oid")
    return value


def parse_twitch(value):
    value = value.strip().lower()
    if re.match(r"^(?:https?://)?(?:www\.|m\.)?twitch\.tv(?:/|$)", value):
        try:
            u = urlsplit(value if re.match(r"^https?://", value) else "https://" + value)
            match = re.fullmatch(r"/([^/]+)/?", u.path)
        except ValueError:
            raise APIError(400, "invalid twitch URL")
        if not match:
            raise APIError(400, "invalid twitch URL; expected https://www.twitch.tv/<login>")
        value = unquote(match.group(1)).strip().lower()
    if not re.fullmatch(r"[a-z0-9_]+", value):
        raise APIError(400, "invalid login")
    return value


def add_item(platform, body):
    if platform == "rplay":
        key = "oid"
        value = parse_rplay(text_field(body, "oid"))
        name = text_field(body, "name")
    else:
        key = "login"
        value = parse_twitch(text_field(body, "login"))
        name = text_field(body, "name", required=False) or value
    item = {"name": name, key: value}
    with WATCH_LOCK:
        watch = load_watchlist()
        for existing in watch[platform]:
            current = str(existing.get(key, ""))
            if (current.lower() == value.lower()) if platform == "twitch" else (current == value):
                raise APIError(409, "already exists")
        watch[platform].append(item)
        write_json(WATCHLIST, watch)
        count = len(watch[platform])
    return 201, {"ok": True, "item": item, "count": count}


def delete_item(platform, value):
    key = "oid" if platform == "rplay" else "login"
    value = value.strip()
    with WATCH_LOCK:
        watch = load_watchlist()
        for i, existing in enumerate(watch[platform]):
            current = str(existing.get(key, ""))
            if (current.lower() == value.lower()) if platform == "twitch" else (current == value):
                removed = watch[platform].pop(i)
                write_json(WATCHLIST, watch)
                return 200, {"ok": True, "removed": removed, "count": len(watch[platform])}
    raise APIError(404, "not found")


def decode_output(data):
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gbk", "replace")


def check_once():
    if not CHECK_LOCK.acquire(blocking=False):
        raise APIError(409, "check already running")
    try:
        python = str(BASE / ".venv" / "Scripts" / "python.exe")
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        proc = subprocess.Popen(
            [python, str(BASE / "stream_watch.py"), "--once"],
            cwd=str(BASE), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=NO_WINDOW,
        )
        try:
            out, _ = proc.communicate(timeout=90)
            code = proc.returncode
            payload = {
                "ok": code == 0, "exit_code": code,
                "output": redact(decode_output(out)),
            }
            payload.update(_check_once_live_fields())
            return (200 if code == 0 else 500), payload
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=10, creationflags=NO_WINDOW,
                    )
                except Exception:
                    pass
            if proc.poll() is None:
                proc.kill()
            try:
                out, _ = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                out = b""
            log_error("Manual check timed out after 90 seconds")
            output = redact(decode_output(out))
            if output and not output.endswith("\n"):
                output += "\n"
            payload = {
                "ok": False, "exit_code": proc.returncode if proc.returncode not in (None, 0) else -1,
                "output": output + "check timed out after 90 seconds",
            }
            payload.update(_check_once_live_fields())
            return 504, payload
    finally:
        CHECK_LOCK.release()


def _check_once_live_fields():
    live = get_live_cache()
    return {
        "cached_at": live.get("cached_at") or "",
        "rplay_count": len(live.get("rplay") or []),
        "twitch_count": len(live.get("twitch") or []),
        "live": live,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "StreamWatchAPI"
    sys_version = ""
    timeout = 30

    def log_message(self, format, *args):
        pass

    def respond(self, status, data):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            if self.command != "HEAD":
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            self.close_connection = True

    def send_error(self, code, message=None, explain=None):
        self.respond(code, {"ok": False, "error": message or self.responses.get(code, ("error",))[0]})

    def authorized(self):
        header = self.headers.get("Authorization", "")
        parts = header.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        expected = TOKEN_FILE.read_text(encoding="utf-8-sig").strip()
        if not expected:
            return False
        return hmac.compare_digest(parts[1].encode("utf-8"), expected.encode("utf-8"))

    def body(self):
        if self.headers.get("Transfer-Encoding"):
            raise APIError(400, "Transfer-Encoding is not supported; use Content-Length")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise APIError(400, "JSON body is required")
        try:
            length = int(raw_length)
        except ValueError:
            raise APIError(400, "invalid Content-Length")
        if length < 0:
            raise APIError(400, "invalid Content-Length")
        if length > MAX_BODY:
            raise APIError(413, "request body too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            raise APIError(400, "invalid JSON body")
        if not isinstance(data, dict):
            raise APIError(400, "JSON body must be an object")
        return data

    def dispatch(self):
        method = self.command if hasattr(self, "command") else ""
        try:
            # Require authentication for every API request, including unknown API routes.
            if not self.authorized():
                self.respond(401, {"ok": False, "error": "unauthorized"})
                return
            try:
                parsed = urlsplit(self.path)
            except ValueError:
                raise APIError(400, "invalid URL")
            path = parsed.path
            routes = {
                "/api/status": "GET",
                "/api/live": "GET",
                "/api/watchlist": "GET",
                "/api/watchlist/rplay": "POST",
                "/api/watchlist/twitch": "POST",
                "/api/notified": "GET",
                "/api/notified/clear": "POST",
                "/api/check-once": "POST",
                "/api/logs": "GET",
            }
            if path in routes:
                if method != routes[path]:
                    raise APIError(405, "method not allowed")
            else:
                match = re.fullmatch(r"/api/watchlist/(rplay|twitch)/([^/]+)", path)
                if not match:
                    raise APIError(404, "not found")
                if method != "DELETE":
                    raise APIError(405, "method not allowed")
                self.respond(*delete_item(match.group(1), unquote(match.group(2))))
                return

            if path == "/api/status":
                result = (200, get_status())
            elif path == "/api/live":
                result = (200, get_live_cache())
            elif path == "/api/watchlist":
                watch = load_watchlist()
                result = (200, {
                    "ok": True,
                    "rplay": [{"name": x.get("name", ""), "oid": x["oid"]} for x in watch["rplay"]],
                    "twitch": [{"name": x.get("name", ""), "login": x["login"]} for x in watch["twitch"]],
                })
            elif path in ("/api/watchlist/rplay", "/api/watchlist/twitch"):
                result = add_item(path.rsplit("/", 1)[1], self.body())
            elif path == "/api/notified":
                result = (200, {"ok": True, **load_daily()})
            elif path == "/api/notified/clear":
                with DAILY_LOCK:
                    write_json(DAILY, {"date": "", "twitch": [], "rplay": []})
                result = (200, {"ok": True})
            elif path == "/api/check-once":
                result = check_once()
            elif path == "/api/logs":
                query = parse_qs(parsed.query, keep_blank_values=True)
                try:
                    lines = int(query.get("lines", ["100"])[0])
                except ValueError:
                    raise APIError(400, "lines must be an integer")
                lines = max(1, min(500, lines))
                result = (200, {"ok": True, "lines": tail_logs(lines)})
            self.respond(*result)
        except APIError as e:
            self.respond(e.status, {"ok": False, "error": e.message})
        except Exception:
            log_error(traceback.format_exc())
            self.respond(500, {"ok": False, "error": "internal server error"})

    do_GET = dispatch
    do_POST = dispatch
    do_DELETE = dispatch
    do_PUT = dispatch
    do_PATCH = dispatch
    do_HEAD = dispatch
    do_OPTIONS = dispatch


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name = str(self.server_address[0])
        self.server_port = self.server_address[1]

    def handle_error(self, request, client_address):
        log_error(traceback.format_exc())


def serve(host):
    failed = False
    while True:
        try:
            server = Server((host, PORT), Handler)
            break
        except OSError as e:
            if not failed:
                log_error(f"Cannot bind {host}:{PORT} ({type(e).__name__}, errno={e.errno}); retrying every 5 seconds")
                failed = True
            time.sleep(5)
    logging.info("Listening on %s:%s", host, PORT)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def main():
    try:
        ensure_token()
        logging.info("Starting StreamWatch API (pid=%s)", os.getpid())
        threading.Thread(target=_status_refresher, name="status-cache", daemon=True).start()
        threads = []
        for host in HOSTS:
            t = threading.Thread(target=serve, args=(host,), name=f"listen-{host}")
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
    except Exception:
        log_error(traceback.format_exc())
        raise SystemExit(1)


if __name__ == "__main__":
    main()
