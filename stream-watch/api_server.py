#!/usr/bin/env python3
"""Authenticated management API for StreamWatch. Python stdlib only."""
import base64
import gzip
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
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from poll_schedule import schedule_status
from runtime_lock import acquire as acquire_lock, is_held

BASE = Path(__file__).resolve().parent
WATCHLIST = BASE / "watchlist.json"
DAILY = BASE / "notified_today.json"
LIVE_CACHE = BASE / "live_cache.json"
TOKEN_FILE = BASE / ".api_token"
WATCHDOG_STATUS = BASE / "watchdog_status.json"
WATCHER_STATUS = BASE / "watcher_status.json"
MISPEAKER_CONFIG = BASE / ".mispeaker.json"
MISPEAKER_STATUS = BASE / ".mispeaker_status.json"
API_MUTEX = "Local\\StreamWatchAPI"
WATCHER_MUTEX = "Local\\StreamWatchWatcher"
WATCHDOG_MUTEX = "Local\\StreamWatchWatchdog"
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
_STATUS_CACHE = {
    "task_state": "Unknown",
    "watcher_running": False,
    "watchdog_running": False,
    "api_running": True,
    "ts": 0.0,
}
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


def _read_json_file(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _query_runtime_status():
    watchdog_running = is_held(WATCHDOG_MUTEX)
    watcher_running = is_held(WATCHER_MUTEX)
    watchdog = _read_json_file(WATCHDOG_STATUS)
    watcher = _read_json_file(WATCHER_STATUS)
    if watcher.get("pid") and watcher_running is False:
        watcher_running = is_held(WATCHER_MUTEX)
    task_state = "Running" if watchdog_running else ("Ready" if watcher_running else "Stopped")
    return {
        "task_state": task_state,
        "watcher_running": watcher_running,
        "watchdog_running": watchdog_running,
        "api_running": True,
        "watchdog": watchdog,
        "watcher": watcher,
    }


def refresh_runtime_status():
    global _STATUS_REFRESHING
    with STATUS_LOCK:
        if _STATUS_REFRESHING:
            return dict(_STATUS_CACHE)
        _STATUS_REFRESHING = True
    try:
        data = _query_runtime_status()
        with STATUS_LOCK:
            _STATUS_CACHE.update(data)
            _STATUS_CACHE["ts"] = time.time()
            return dict(_STATUS_CACHE)
    finally:
        with STATUS_LOCK:
            _STATUS_REFRESHING = False


def runtime_status():
    now = time.time()
    with STATUS_LOCK:
        age = now - _STATUS_CACHE["ts"]
        if _STATUS_CACHE["ts"] and age < STATUS_TTL:
            return dict(_STATUS_CACHE)
        stale = dict(_STATUS_CACHE)
    if stale.get("ts"):
        threading.Thread(target=refresh_runtime_status, name="status-refresh", daemon=True).start()
        return stale
    return refresh_runtime_status()


def _status_refresher():
    while True:
        try:
            refresh_runtime_status()
        except Exception:
            log_error("Background status refresh failed")
        time.sleep(STATUS_TTL)



def _watched_ids(watch):
    rplay = {str(item.get("oid") or "") for item in watch.get("rplay") or []}
    twitch = {str(item.get("login") or "").lower() for item in watch.get("twitch") or []}
    return rplay, twitch


def _filter_live_lists(rplay, twitch, watch):
    rplay_ids, twitch_ids = _watched_ids(watch)
    return (
        [item for item in (rplay or []) if str(item.get("oid") or "") in rplay_ids],
        [item for item in (twitch or []) if str(item.get("login") or "").lower() in twitch_ids],
    )


def prune_live_cache():
    if not LIVE_CACHE.exists():
        return
    data = read_json(LIVE_CACHE)
    if not isinstance(data, dict):
        return
    with WATCH_LOCK:
        watch = load_watchlist()
        rplay, twitch = _filter_live_lists(data.get("rplay"), data.get("twitch"), watch)
    data["rplay"] = rplay
    data["twitch"] = twitch
    write_json(LIVE_CACHE, data)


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
    with WATCH_LOCK:
        watch = load_watchlist()
        rplay, twitch = _filter_live_lists(data.get("rplay"), data.get("twitch"), watch)
    return {
        "ok": True,
        "cached": True,
        "cached_at": data.get("cached_at") or "",
        "rplay_ok": bool(data.get("rplay_ok")),
        "twitch_ok": bool(data.get("twitch_ok")),
        "rplay": rplay,
        "twitch": twitch,
    }


def get_status():
    runtime = runtime_status()
    now = datetime.now(TZ)
    schedule = schedule_status(now)
    watcher = runtime.get("watcher") or {}
    if watcher.get("poll_interval_sec"):
        schedule["poll_interval_sec"] = int(watcher["poll_interval_sec"])
    if watcher.get("poll_profile"):
        schedule["poll_profile"] = watcher["poll_profile"]
    with WATCH_LOCK:
        watch = load_watchlist()
        counts = {k: len(watch[k]) for k in ("rplay", "twitch")}
    daily = load_daily()
    last = tail_logs(1)
    payload = {
        "ok": True,
        "server_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "Asia/Shanghai",
        "task_state": runtime.get("task_state") or "Unknown",
        "watcher_running": bool(runtime.get("watcher_running")),
        "watchdog_running": bool(runtime.get("watchdog_running")),
        "api_running": True,
        "service_mode": "interactive-watchdog",
        "watchlist_counts": counts,
        "notified_today": {
            "date": daily["date"],
            "rplay_count": len(daily["rplay"]),
            "twitch_count": len(daily["twitch"]),
        },
        "last_log": last[-1] if last else "",
        "mispeaker": mispeaker_status(),
    }
    payload.update(schedule)
    return payload


def mispeaker_status():
    enabled = False
    configured = MISPEAKER_CONFIG.exists()
    if configured:
        try:
            cfg = json.loads(MISPEAKER_CONFIG.read_text(encoding="utf-8-sig"))
            if isinstance(cfg, dict):
                enabled = bool(cfg.get("enabled")) and bool(str(cfg.get("app_id") or "").strip()) and bool(
                    str(cfg.get("app_key") or "").strip()
                )
        except (OSError, ValueError, TypeError):
            enabled = False
    last_ok = None
    last_result = ""
    last_at = ""
    if MISPEAKER_STATUS.exists():
        try:
            saved = json.loads(MISPEAKER_STATUS.read_text(encoding="utf-8-sig"))
            if isinstance(saved, dict):
                last_ok = saved.get("last_ok")
                last_result = str(saved.get("last_result") or "")
                last_at = str(saved.get("last_at") or "")
        except (OSError, ValueError, TypeError):
            pass
    return {
        "enabled": enabled,
        "configured": configured,
        "last_ok": last_ok,
        "last_result": last_result,
        "last_at": last_at,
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


def _http_json(url, headers=None, data=None, timeout=12):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read() if e.fp else b""
        status = e.code
    except (urllib.error.URLError, TimeoutError, OSError):
        raise APIError(502, "平台查询失败，请稍后重试")
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError:
            raise APIError(502, "平台返回无法解析")
    if status == 404:
        return status, None
    if status >= 400:
        raise APIError(502, "平台查询失败，请稍后重试")
    if not raw:
        return status, None
    try:
        return status, json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise APIError(502, "平台返回无法解析")


def _rplay_display_name(meta):
    if not isinstance(meta, dict):
        return ""
    multi = meta.get("multiLangNick")
    if isinstance(multi, dict):
        for key in ("zh", "cn", "en", "jp", "ko"):
            value = multi.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    nick = meta.get("nickname")
    return nick.strip() if isinstance(nick, str) else ""


def resolve_rplay(value):
    oid = parse_rplay(value)
    status, data = _http_json(
        "https://api.rplay.live/account/getuser?userOid=" + quote(oid),
        headers={
            "User-Agent": "Mozilla/5.0",
            "platform-type": "rplay",
            "Accept-Encoding": "gzip",
        },
    )
    if status == 404 or not isinstance(data, dict):
        raise APIError(404, "找不到该 RPLAY 主播，请检查链接或 oid")
    found = str(data.get("_id") or data.get("oid") or "").strip()
    name = _rplay_display_name(data)
    if not found or found != oid or not name:
        raise APIError(404, "找不到该 RPLAY 主播，请检查链接或 oid")
    return {"platform": "rplay", "oid": oid, "name": name}


def resolve_twitch(value):
    login = parse_twitch(value)
    payload = json.dumps({
        "query": "query($login:String!){user(login:$login){login displayName}}",
        "variables": {"login": login},
    }).encode("utf-8")
    _, data = _http_json(
        "https://gql.twitch.tv/gql",
        headers={
            "Client-ID": "kimne78kx3ncx6brgo4mv6wki5h1ko",
            "Content-Type": "application/json",
        },
        data=payload,
    )
    user = data.get("data", {}).get("user") if isinstance(data, dict) else None
    if not isinstance(user, dict) or not user.get("login"):
        raise APIError(404, "找不到该 Twitch 主播，请检查链接或 login")
    name = str(user.get("displayName") or user.get("login")).strip()
    return {"platform": "twitch", "login": str(user["login"]).strip().lower(), "name": name}


def resolve_item(platform, query):
    if platform == "rplay":
        return resolve_rplay(query)
    if platform == "twitch":
        return resolve_twitch(query)
    raise APIError(400, "platform must be rplay or twitch")


def add_item(platform, body):
    if platform == "rplay":
        key = "oid"
        resolved = resolve_rplay(text_field(body, "oid"))
        value = resolved["oid"]
        name = resolved["name"]
    else:
        key = "login"
        resolved = resolve_twitch(text_field(body, "login"))
        value = resolved["login"]
        name = resolved["name"]
    item = {"name": name, key: value}
    with WATCH_LOCK:
        watch = load_watchlist()
        for existing in watch[platform]:
            current = str(existing.get(key, ""))
            if (current.lower() == value.lower()) if platform == "twitch" else (current == value):
                raise APIError(409, "已在关注列表中")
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
                prune_live_cache()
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
            [python, str(BASE / "stream_watch.py"), "--once", "--no-notify"],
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
                "/api/resolve": "GET",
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
            elif path == "/api/resolve":
                query = parse_qs(parsed.query, keep_blank_values=True)
                platform = (query.get("platform", [""])[0] or "").strip().lower()
                raw = (query.get("q", [""])[0] or "").strip()
                if not raw:
                    raise APIError(400, "q is required")
                if len(raw) > 2048:
                    raise APIError(400, "q is too long")
                result = (200, {"ok": True, "item": resolve_item(platform, raw)})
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
        if not acquire_lock(API_MUTEX):
            logging.info("StreamWatch API already running, exit")
            return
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
