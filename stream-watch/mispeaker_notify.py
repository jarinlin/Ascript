"""Async Xiaomi speaker announcements for StreamWatch. Never blocks polling or Telegram."""
from __future__ import annotations

import hashlib
import hmac
import json
import queue
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / ".mispeaker.json"
STATUS_FILE = BASE / ".mispeaker_status.json"
DEFAULT_ENDPOINT = "http://100.116.53.50:8898/speak"
DEFAULT_TIMEOUT_SEC = 5.0
RETRY_BACKOFF_SEC = 0.6
SPEAK_PATH = "/speak"
MAX_PHRASE_CHARS = 25
MERGE_THRESHOLD = 3

_KEEP_CHARS = re.compile(r"[^\w\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+", re.UNICODE)
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")

_QUEUE: queue.Queue[str] = queue.Queue()
_WORKER_LOCK = threading.Lock()
_WORKER_STARTED = False
_STATUS_LOCK = threading.Lock()


def _now_text():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def load_config():
    if not CONFIG_FILE.exists():
        return None
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def channel_status():
    cfg = load_config() or {}
    enabled = bool(cfg.get("enabled")) and bool(str(cfg.get("app_id") or "").strip()) and bool(
        str(cfg.get("app_key") or "").strip()
    )
    status = {
        "enabled": enabled,
        "configured": CONFIG_FILE.exists(),
        "last_ok": None,
        "last_result": "",
        "last_at": "",
    }
    if STATUS_FILE.exists():
        try:
            saved = json.loads(STATUS_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(saved, dict):
                status["last_ok"] = saved.get("last_ok")
                status["last_result"] = str(saved.get("last_result") or "")
                status["last_at"] = str(saved.get("last_at") or "")
        except (OSError, ValueError, TypeError):
            pass
    return status


def write_status(ok, result):
    payload = {
        "last_ok": bool(ok) if ok is not None else None,
        "last_result": str(result or "")[:180],
        "last_at": _now_text(),
    }
    tmp = STATUS_FILE.with_suffix(".json.tmp")
    with _STATUS_LOCK:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(STATUS_FILE)


def encode_speak_body(text):
    return json.dumps({"text": text}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sign_speak_request(app_key, timestamp, nonce, raw_body):
    message = b"POST\n/speak\n" + timestamp.encode("ascii") + b"\n" + nonce.encode("ascii") + b"\n" + raw_body
    return hmac.new(app_key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def new_nonce():
    return secrets.token_hex(16)


def clean_spoken_name(value):
    text = _URL_RE.sub("", str(value or ""))
    text = text.replace("\r", " ").replace("\n", " ")
    text = _KEEP_CHARS.sub("", text)
    text = _SPACE_RE.sub("", text)
    return text.strip()


def readable_name(hit):
    platform = str(hit.get("platform") or "")
    if platform == "Twitch":
        candidates = (
            hit.get("name"),
            hit.get("live_name"),
            hit.get("app_name"),
            hit.get("login"),
            hit.get("login_key"),
        )
    else:
        candidates = (
            hit.get("live_name"),
            hit.get("app_name"),
            hit.get("name"),
            hit.get("creator_oid"),
        )
    for item in candidates:
        cleaned = clean_spoken_name(item)
        if cleaned:
            return cleaned
    return "主播"


def spoken_line(hit):
    platform = "Twitch" if str(hit.get("platform") or "") == "Twitch" else "RPLAY"
    suffix = f"在 {platform} 开播了"
    name = readable_name(hit)
    budget = max(2, MAX_PHRASE_CHARS - len(suffix))
    if len(name) > budget:
        name = name[:budget]
    return f"{name}{suffix}"


def spoken_texts(hits):
    items = [h for h in hits if isinstance(h, dict)]
    if not items:
        return []
    if len(items) > MERGE_THRESHOLD:
        return [f"有 {len(items)} 位关注的主播开播了，详情看手机通知"]
    return [spoken_line(hit) for hit in items]


def _queue_full(status, body):
    if status != 503:
        return False
    text = (body or b"").decode("utf-8", errors="ignore").lower()
    return "queue_full" in text or not text.strip()


def post_speak(text, cfg=None, timeout_sec=None):
    cfg = cfg if cfg is not None else load_config()
    if not cfg or not cfg.get("enabled"):
        return False, "disabled"
    app_id = str(cfg.get("app_id") or "").strip()
    app_key = str(cfg.get("app_key") or "").strip()
    endpoint = str(cfg.get("endpoint") or DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT
    if not app_id or not app_key:
        return False, "missing_credentials"
    timeout = float(timeout_sec if timeout_sec is not None else cfg.get("timeout_sec") or DEFAULT_TIMEOUT_SEC)
    raw_body = encode_speak_body(text)
    last_info = "not_sent"
    for attempt in range(2):
        timestamp = str(int(time.time()))
        nonce = new_nonce()
        signature = sign_speak_request(app_key, timestamp, nonce, raw_body)
        req = urllib.request.Request(
            endpoint,
            data=raw_body,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "X-App-Id": app_id,
                "X-Timestamp": timestamp,
                "X-Nonce": nonce,
                "X-Signature": signature,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 0) or 0)
                body = resp.read() if hasattr(resp, "read") else b""
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                body = exc.read() or b""
            except Exception:
                body = b""
        except Exception as exc:
            last_info = type(exc).__name__
            if attempt == 0:
                time.sleep(RETRY_BACKOFF_SEC)
                continue
            return False, last_info
        if status == 202:
            return True, "queued"
        last_info = f"http_{status}"
        if attempt == 0 and (_queue_full(status, body) or status >= 500):
            time.sleep(RETRY_BACKOFF_SEC)
            continue
        return False, last_info
    return False, last_info


def _ensure_worker(log):
    global _WORKER_STARTED
    with _WORKER_LOCK:
        if _WORKER_STARTED:
            return
        thread = threading.Thread(target=_worker, args=(log,), name="mispeaker-speak", daemon=True)
        thread.start()
        _WORKER_STARTED = True


def _worker(log):
    while True:
        text = _QUEUE.get()
        try:
            ok, info = post_speak(text)
            write_status(ok, info)
            if ok:
                log(f"小爱音箱 入队成功 202：{text}")
            else:
                log(f"小爱音箱 失败：{info}")
        except Exception as exc:  # noqa: BLE001
            write_status(False, type(exc).__name__)
            try:
                log(f"小爱音箱 失败：{type(exc).__name__}")
            except Exception:
                pass
        finally:
            _QUEUE.task_done()


def wait_idle(timeout_sec=12.0):
    deadline = time.time() + max(0.1, float(timeout_sec))
    while time.time() < deadline:
        if _QUEUE.unfinished_tasks == 0:
            return True
        time.sleep(0.05)
    return _QUEUE.unfinished_tasks == 0


def enqueue_hits(hits, log):
    try:
        cfg = load_config()
        if not cfg:
            if hits:
                log("小爱音箱 跳过：未配置")
                write_status(None, "skipped_unconfigured")
            return
        if not cfg.get("enabled"):
            if hits:
                log("小爱音箱 跳过：未启用")
                write_status(None, "skipped_disabled")
            return
        texts = spoken_texts(hits)
        if not texts:
            return
        _ensure_worker(log)
        for text in texts:
            _QUEUE.put(text)
    except Exception as exc:  # noqa: BLE001
        try:
            log(f"小爱音箱 跳过：{type(exc).__name__}")
        except Exception:
            pass


def test_speak(text="开播提醒测试"):
    cfg = load_config()
    if not cfg:
        return False, "missing_config"
    if not cfg.get("enabled"):
        return False, "disabled"
    ok, info = post_speak(text, cfg=cfg)
    write_status(ok, info)
    return ok, info
