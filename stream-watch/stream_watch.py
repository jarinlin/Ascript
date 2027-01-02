#!/usr/bin/env python3
"""RPLAY + Twitch 开播提醒 -> Telegram。无需登录任一平台。
RPLAY: livestreams 接口需 x-browser-pass（Turnstile 换取，约 600 秒有效）。
  平时用缓存 pass 纯 HTTP 轮询；pass 失效时才开 Playwright Chromium 续期。
Twitch: 公开 GQL（网页端 Client-ID），批量查 stream。
去重: state.json 记录已通知场次，同一场只通知一次。
"""
import argparse
import gzip
import http.client
import json
import os
import ssl
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

from mispeaker_notify import enqueue_hits as enqueue_mispeaker, test_speak as test_mispeaker, wait_idle as wait_mispeaker
from poll_schedule import current_poll_interval, current_poll_profile
from runtime_lock import acquire as acquire_lock

BASE = Path(__file__).resolve().parent
STATE = BASE / "state.json"
DAILY = BASE / "notified_today.json"
PASS_FILE = BASE / ".browser_pass.json"
LOG = BASE / "watch.log"
# 不写死 Chrome 140：优先用续期时真实浏览器的 UA，避免和 Client Hints 冲突触发 Turnstile 600010
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")
UA_FILE = BASE / ".browser_ua.txt"
TWITCH_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"  # Twitch 网页端公开 ID
PASS_RENEW_AHEAD = 120
TWITCH_BATCH_SIZE = 10
TWITCH_BATCH_TIMEOUT = 8
TWITCH_BATCH_RETRIES = 2
RPLAY_HTTP_TIMEOUT = 10
CONN_MAX_IDLE_SEC = 30
_LOG_LOCK = threading.Lock()
_BROWSER_LOCK = threading.Lock()
_RENEW_GUARD = threading.Lock()
_RENEW_INFLIGHT = False
_SSL_CTX = ssl.create_default_context()
_BLOCKED_RESOURCE_TYPES = {"image", "media", "font", "stylesheet"}
_BROWSER_IMAGES = {"chrome.exe", "msedge.exe", "chromium.exe"}


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    with _LOG_LOCK:
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        try:
            print(line, flush=True)
        except Exception:
            pass


def current_ua():
    try:
        if UA_FILE.exists():
            saved = UA_FILE.read_text(encoding="utf-8").strip()
            if saved:
                return saved
    except OSError:
        pass
    return UA


def _header_get(headers, name, default=None):
    if not headers:
        return default
    if name in headers:
        return headers[name]
    low = name.lower()
    for key, value in headers.items():
        if str(key).lower() == low:
            return value
    return default


class _ConnPool:
    def __init__(self, host, maxsize=8, max_idle=CONN_MAX_IDLE_SEC):
        self.host = host
        self.maxsize = maxsize
        self.max_idle = max_idle
        self._lock = threading.Lock()
        self._idle = []

    def acquire(self, timeout):
        now = time.time()
        conn = None
        stale = []
        with self._lock:
            while self._idle:
                cand, released_at = self._idle.pop()
                if now - released_at <= self.max_idle:
                    conn = cand
                    break
                stale.append(cand)
        for old in stale:
            try:
                old.close()
            except Exception:
                pass
        if conn is None:
            conn = http.client.HTTPSConnection(
                self.host, timeout=timeout, context=_SSL_CTX)
        else:
            conn.timeout = timeout
        return conn

    def release(self, conn):
        with self._lock:
            if len(self._idle) < self.maxsize:
                self._idle.append((conn, time.time()))
                return
        try:
            conn.close()
        except Exception:
            pass

    def discard(self, conn):
        try:
            conn.close()
        except Exception:
            pass


_POOLS = {}
_POOLS_LOCK = threading.Lock()


def _pool_for(host):
    with _POOLS_LOCK:
        pool = _POOLS.get(host)
        if pool is None:
            pool = _ConnPool(host)
            _POOLS[host] = pool
        return pool


def http_json(url, data=None, headers=None, timeout=20):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return _http_json_urllib(url, data=data, headers=headers, timeout=timeout)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    h = {
        "User-Agent": current_ua(),
        "Accept-Encoding": "gzip",
        "Connection": "keep-alive",
        "Host": parsed.hostname,
    }
    if headers:
        h.update(headers)
    body = None
    method = "GET"
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
        method = "POST"
    pool = _pool_for(parsed.hostname)
    last_err = None
    for _attempt in range(3):
        conn = pool.acquire(timeout)
        try:
            conn.timeout = timeout
            conn.request(method, path, body=body, headers=h)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = {k: v for k, v in resp.getheaders()}
            encoding = (_header_get(resp_headers, "Content-Encoding") or "").lower()
            if encoding == "gzip":
                raw = gzip.decompress(raw)
            payload = json.loads(raw.decode("utf-8", "replace"))
            status = resp.status
            pool.release(conn)
            return status, resp_headers, payload
        except Exception as e:  # noqa: BLE001
            last_err = e
            pool.discard(conn)
    raise last_err


def _http_json_urllib(url, data=None, headers=None, timeout=20):
    h = {"User-Agent": current_ua(), "Accept-Encoding": "gzip"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return r.status, dict(r.headers), json.loads(raw.decode("utf-8", "replace"))


def tg_send(text):
    token = (BASE / ".tg_token").read_text(encoding="utf-8").strip()
    chat = (BASE / ".tg_chat_id").read_text(encoding="utf-8").strip()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode(
        {"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read()).get("ok") is True


# ---------------- RPLAY ----------------
RPLAY_URL = ("https://api.rplay.live/live/livestreams"
             "?lang=en&platformType=rplay&regionalSfwBypass=true")


def rplay_fetch_with_pass(pass_value):
    status, headers, data = http_json(
        RPLAY_URL,
        headers={"x-browser-pass": pass_value, "platform-type": "rplay"},
        timeout=RPLAY_HTTP_TIMEOUT)
    if _header_get(headers, "x-browser-check") == "required":
        return None
    return data if isinstance(data, list) else None


def _load_pass_record():
    if not PASS_FILE.exists():
        return None
    try:
        saved = json.loads(PASS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(saved, dict) or not saved.get("pass"):
        return None
    return saved


def _pass_expires_at(saved):
    if not saved:
        return 0.0
    if saved.get("expires_at"):
        try:
            return float(saved["expires_at"])
        except (TypeError, ValueError):
            pass
    try:
        return float(saved.get("renew_at", 0)) + PASS_RENEW_AHEAD
    except (TypeError, ValueError):
        return 0.0


def pass_remaining_seconds():
    saved = _load_pass_record()
    if not saved:
        return None
    return _pass_expires_at(saved) - time.time()


def _save_pass(pass_value, expires):
    expires = int(expires or 600)
    now = time.time()
    PASS_FILE.write_text(json.dumps({
        "pass": pass_value,
        "renew_at": now + max(0, expires - PASS_RENEW_AHEAD),
        "expires_at": now + expires,
    }), encoding="utf-8")


def _should_allow_request(url, resource_type):
    host = (urlparse(url).hostname or "").lower()
    if host.endswith("challenges.cloudflare.com") or host.endswith("cloudflare.com"):
        return True
    if resource_type in _BLOCKED_RESOURCE_TYPES:
        return False
    return True


def _page_evaluate(page, expression):
    try:
        return page.evaluate(expression, isolated_context=False)
    except TypeError:
        return page.evaluate(expression)


def _process_table():
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snap == wintypes.HANDLE(-1).value:
        return {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    table = {}
    try:
        if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return {}
        while True:
            table[int(entry.th32ProcessID)] = (
                int(entry.th32ParentProcessID),
                entry.szExeFile.lower(),
            )
            if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snap)
    return table


def _browser_pids():
    return {pid for pid, (_, name) in _process_table().items() if name in _BROWSER_IMAGES}


def _expand_pids(roots):
    table = _process_table()
    owned = set(roots)
    changed = True
    while changed:
        changed = False
        for pid, (parent, _) in table.items():
            if pid not in owned and parent in owned:
                owned.add(pid)
                changed = True
    return owned


def _hide_windows_from_taskbar(pids):
    if os.name != "nt" or not pids:
        return
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    SW_HIDE = 0
    SW_SHOWNOACTIVATE = 4
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids:
            return True
        if not user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            return True
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.ShowWindow(hwnd, SW_HIDE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        user32.SetWindowPos(hwnd, None, -32000, -32000, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(
            hwnd, None, -32000, -32000, 0, 0,
            SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
        return True

    user32.EnumWindows(_enum, 0)


class _TaskbarHider:
    def __init__(self, before_pids):
        self.before = set(before_pids)
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        if os.name != "nt":
            return
        self.thread = threading.Thread(target=self._run, name="hide-renew-browser", daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stop.wait(0.15):
            owned = _expand_pids(_browser_pids() - self.before)
            _hide_windows_from_taskbar(owned)

    def close(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=1.5)


def rplay_renew_via_browser():
    """用本机真实 Chrome 打开直播页，等页面自己过 Turnstile 并请求直播列表。
    页面没有自己发出请求时，再用 retry:auto 显式执行一次 Turnstile。返回 list 或 None。"""
    with _BROWSER_LOCK:
        return _rplay_renew_via_browser_locked()


def _rplay_renew_via_browser_locked():
    try:
        from patchright.sync_api import sync_playwright
    except ImportError:
        from playwright.sync_api import sync_playwright
    fallback_js = r"""
    async () => {
      const waitTurnstile = async (ms) => {
        const start = Date.now();
        while (!(window.turnstile && typeof window.turnstile.render === 'function')) {
          if (Date.now() - start > ms) return false;
          await new Promise(r => setTimeout(r, 50));
        }
        return true;
      };
      if (!(await waitTurnstile(1500))) {
        await new Promise((res, rej) => {
          const exist = document.querySelector('script[src*="turnstile/v0/api.js"]');
          if (exist) { res(); return; }
          const s = document.createElement('script');
          s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
          s.onload = res; s.onerror = () => rej('turnstile script load failed');
          document.head.appendChild(s);
        });
        if (!(await waitTurnstile(15000))) {
          throw new Error('turnstile is not ready');
        }
      }
      const token = await new Promise((res, rej) => {
        const d = document.createElement('div'); document.body.appendChild(d);
        turnstile.render(d, {sitekey: '0x4AAAAAAFpJTWip4zXSkTi4', retry: 'auto',
          callback: res, 'error-callback': e => rej('turnstile:' + e)});
        setTimeout(() => rej('turnstile timeout'), 45000);
      });
      const r = await fetch('https://api.rplay.live/live/livestreams?lang=en&platformType=rplay&regionalSfwBypass=true',
        {headers: {'x-turnstile-token': token, 'platform-type': 'rplay'}});
      const text = await r.text();
      return {status: r.status, pass: r.headers.get('x-browser-pass'),
              expires: r.headers.get('x-browser-pass-expires-in'),
              check: r.headers.get('x-browser-check'), body: text};
    }"""
    profile = str(BASE / "browser_profile")
    last_err = None
    for headless in (False,):
        captured = {"pass": None, "expires": None, "data": None, "check": None,
                    "list_seen": False}
        ctx = None
        hider = None
        try:
            with sync_playwright() as p:
                kw = dict(headless=False, locale="ko-KR", timezone_id="Asia/Seoul",
                          no_viewport=True,
                          args=["--window-position=-32000,-32000", "--window-size=1280,800"])
                launch_err = None
                before_pids = _browser_pids()
                for channel in ("chrome", "msedge", None):
                    try:
                        if channel:
                            ctx = p.chromium.launch_persistent_context(
                                profile, channel=channel, **kw)
                        else:
                            ctx = p.chromium.launch_persistent_context(profile, **kw)
                        break
                    except Exception as e:  # noqa: BLE001
                        launch_err = e
                        ctx = None
                if ctx is None:
                    raise launch_err or RuntimeError("browser launch failed")
                hider = _TaskbarHider(before_pids)
                hider.start()

                def on_response(resp):
                    try:
                        url = resp.url or ""
                        if "rplay" not in url:
                            return
                        headers = resp.headers
                        pv = headers.get("x-browser-pass")
                        if pv:
                            captured["pass"] = pv
                            captured["expires"] = headers.get("x-browser-pass-expires-in")
                        if headers.get("x-browser-check"):
                            captured["check"] = headers.get("x-browser-check")
                        if "/live/livestreams" in url:
                            captured["list_seen"] = True
                            if resp.status == 200:
                                try:
                                    data = resp.json()
                                except Exception:
                                    data = None
                                if isinstance(data, list) and headers.get("x-browser-check") != "required":
                                    captured["data"] = data
                    except Exception:
                        pass

                def on_route(route):
                    req = route.request
                    try:
                        if _should_allow_request(req.url, req.resource_type):
                            route.continue_()
                        else:
                            route.abort()
                    except Exception:
                        try:
                            route.continue_()
                        except Exception:
                            pass

                ctx.on("response", on_response)
                ctx.add_init_script(
                    "try{localStorage.setItem('regionalSfwBypass','true')}catch(e){}")
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.route("**/*", on_route)
                page.goto("https://rplay.live/p/live",
                          wait_until="domcontentloaded", timeout=60000)
                try:
                    real_ua = _page_evaluate(page, "() => navigator.userAgent")
                    if real_ua:
                        UA_FILE.write_text(real_ua, encoding="utf-8")
                except Exception:
                    pass
                deadline = time.time() + 3
                while time.time() < deadline:
                    if captured["data"] is not None and captured["pass"]:
                        break
                    page.wait_for_timeout(50)
                if captured["data"] is not None:
                    if captured["pass"]:
                        _save_pass(captured["pass"], captured["expires"])
                    ctx.close()
                    ctx = None
                    return captured["data"]
                if captured["pass"]:
                    _save_pass(captured["pass"], captured["expires"])
                    ctx.close()
                    ctx = None
                    data = rplay_fetch_with_pass(captured["pass"])
                    if data is not None:
                        return data
                    last_err = f"headless={headless} 已拿到 pass 但 HTTP 列表失败"
                    log(f"RPLAY 浏览器续期未成功: {last_err}")
                    continue
                if captured["list_seen"]:
                    extra = time.time() + 8
                    while time.time() < extra:
                        if captured["data"] is not None and captured["pass"]:
                            break
                        page.wait_for_timeout(50)
                    if captured["data"] is not None:
                        if captured["pass"]:
                            _save_pass(captured["pass"], captured["expires"])
                        ctx.close()
                        ctx = None
                        return captured["data"]
                try:
                    out = _page_evaluate(page, fallback_js)
                except Exception as eval_err:
                    if captured.get("data") is not None:
                        if captured.get("pass"):
                            _save_pass(captured["pass"], captured.get("expires"))
                        ctx.close()
                        ctx = None
                        return captured["data"]
                    page.wait_for_timeout(500)
                    out = _page_evaluate(page, fallback_js)
                ctx.close()
                ctx = None
            if out.get("pass"):
                _save_pass(out["pass"], out.get("expires"))
            data = json.loads(out.get("body") or "[]")
            if isinstance(data, list) and out.get("check") != "required":
                return data
            last_err = f"headless={headless} check={out.get('check')} status={out.get('status')}"
        except Exception as e:  # noqa: BLE001
            last_err = f"headless={headless} {e}"
            if captured.get("data") is not None:
                if captured.get("pass"):
                    try:
                        _save_pass(captured["pass"], captured.get("expires"))
                    except Exception:
                        pass
                return captured["data"]
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass
            if hider is not None:
                hider.close()
        log(f"RPLAY 浏览器续期未成功: {last_err}")
    return None


def rplay_live_list():
    saved = _load_pass_record()
    if saved:
        try:
            if time.time() < _pass_expires_at(saved) - 5:
                data = rplay_fetch_with_pass(saved["pass"])
                if data is not None:
                    return data
        except Exception as e:  # noqa: BLE001
            log(f"RPLAY 缓存 pass 读取失败: {e}")
    return rplay_renew_via_browser()


def maybe_prerenew_pass():
    """常驻轮询时，pass 剩余不足 120 秒则后台续期，避免卡住下一轮拉取。"""
    global _RENEW_INFLIGHT
    remain = pass_remaining_seconds()
    if remain is None or remain >= PASS_RENEW_AHEAD:
        return
    with _RENEW_GUARD:
        if _RENEW_INFLIGHT:
            return
        _RENEW_INFLIGHT = True

    def _worker():
        global _RENEW_INFLIGHT
        try:
            rplay_renew_via_browser()
        except Exception as e:  # noqa: BLE001
            log(f"RPLAY 提前续期失败: {e}")
        finally:
            with _RENEW_GUARD:
                _RENEW_INFLIGHT = False

    threading.Thread(target=_worker, name="rplay-prerenew", daemon=True).start()


def sleep_with_prerenew(seconds):
    end = time.time() + max(0, seconds)
    while True:
        maybe_prerenew_pass()
        remain = end - time.time()
        if remain <= 0:
            return
        time.sleep(min(5, remain))


# ---------------- Twitch ----------------
def _twitch_query_chunk(chunk):
    parts = [f'u{i}:user(login:"{w["login"]}")'
             "{login displayName stream{id title viewersCount createdAt}}"
             for i, w in enumerate(chunk)]
    query = "query{" + " ".join(parts) + "}"
    _, _, resp = http_json(
        "https://gql.twitch.tv/gql", data={"query": query},
        headers={"Client-ID": TWITCH_CLIENT_ID}, timeout=TWITCH_BATCH_TIMEOUT)
    data = resp.get("data") or {}
    out = []
    today = time.strftime("%Y-%m-%d")
    for i, w in enumerate(chunk):
        u = data.get(f"u{i}")
        if u and u.get("stream"):
            s = u["stream"]
            out.append({"name": u.get("displayName") or w["name"],
                        "app_name": u["login"],
                        "live_name": u.get("displayName") or w["name"],
                        "login": u["login"], "title": s.get("title") or "",
                        "viewers": s.get("viewersCount"),
                        "key": f'twitch:{u["login"]}:{today}',
                        "login_key": u["login"],
                        "url": f'https://www.twitch.tv/{u["login"]}'})
    return out


def twitch_live(watch):
    if not watch:
        return [], True
    chunks = [watch[start:start + TWITCH_BATCH_SIZE]
              for start in range(0, len(watch), TWITCH_BATCH_SIZE)]
    out = []
    failed_chunks = []
    workers = min(8, len(chunks))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_twitch_query_chunk, chunk): idx
                   for idx, chunk in enumerate(chunks)}
        for fut in as_completed(futures):
            idx = futures[fut]
            try:
                out.extend(fut.result())
            except Exception as e:  # noqa: BLE001
                failed_chunks.append((idx, chunks[idx], e))
    failed = 0
    for idx, chunk, first_err in failed_chunks:
        last_err = first_err
        recovered = False
        for _attempt in range(TWITCH_BATCH_RETRIES):
            try:
                out.extend(_twitch_query_chunk(chunk))
                recovered = True
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
        if recovered:
            log(f"Twitch 批次 {idx + 1}/{len(chunks)} 重试成功")
            continue
        failed += 1
        log(f"Twitch 批次 {idx + 1}/{len(chunks)} 失败: {last_err}")
    if failed and failed == len(chunks):
        raise RuntimeError(f"Twitch 全部 {failed} 个批次失败")
    if failed:
        log(f"Twitch 部分批次失败 {failed}/{len(chunks)}，其余批次结果仍可用")
    return out, failed == 0


# ---------------- 主循环 ----------------
def load_state():
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"notified": {}}


def save_state(state):
    cutoff = time.time() - 7 * 86400
    state["notified"] = {k: v for k, v in state["notified"].items() if v > cutoff}
    STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def today_str():
    return time.strftime("%Y-%m-%d")


def empty_daily():
    return {"date": "", "twitch": [], "rplay": []}


def clear_daily():
    DAILY.write_text(json.dumps(empty_daily(), ensure_ascii=False, indent=2), encoding="utf-8")


def load_daily():
    today = today_str()
    data = empty_daily()
    if DAILY.exists():
        try:
            loaded = json.loads(DAILY.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = empty_daily()
    if data.get("date") != today:
        data = {"date": today, "twitch": [], "rplay": []}
        save_daily(data)
    data.setdefault("twitch", [])
    data.setdefault("rplay", [])
    return data


def save_daily(data):
    DAILY.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def already_notified_today(daily, hit):
    if hit.get("platform") == "Twitch":
        login = (hit.get("login_key") or hit.get("login") or "").lower()
        return login in [x.lower() for x in daily.get("twitch", [])]
    oid = hit.get("creator_oid") or ""
    return oid in daily.get("rplay", [])


def mark_notified_today(daily, hit):
    if hit.get("platform") == "Twitch":
        login = hit.get("login_key") or hit.get("login") or ""
        if login and login not in daily["twitch"]:
            daily["twitch"].append(login)
    else:
        oid = hit.get("creator_oid") or ""
        if oid and oid not in daily["rplay"]:
            daily["rplay"].append(oid)
    save_daily(daily)


def write_watcher_status(interval, profile):
    payload = {
        "pid": os.getpid(),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "run_mode": "24h",
        "poll_interval_sec": int(interval),
        "poll_profile": profile,
    }
    tmp = WATCHER_STATUS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(WATCHER_STATUS)


LIVE_CACHE = BASE / "live_cache.json"
WATCHER_STATUS = BASE / "watcher_status.json"
WATCHER_MUTEX = "Local\\StreamWatchWatcher"


def save_live_cache(hits, rplay_ok, twitch_ok):
    previous = {"rplay": [], "twitch": []}
    if LIVE_CACHE.exists():
        try:
            loaded = json.loads(LIVE_CACHE.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                previous = loaded
        except Exception:
            previous = {"rplay": [], "twitch": []}
    rplay = []
    twitch = []
    for h in hits:
        item = {
            "platform": h.get("platform"),
            "name": h.get("name") or "",
            "app_name": h.get("app_name") or "",
            "live_name": h.get("live_name") or "",
            "title": h.get("title") or "",
            "viewers": h.get("viewers"),
            "url": h.get("url") or "",
        }
        if h.get("platform") == "Twitch":
            item["login"] = h.get("login") or h.get("login_key") or ""
            twitch.append(item)
        else:
            item["oid"] = h.get("creator_oid") or ""
            rplay.append(item)
    if not rplay_ok:
        rplay = previous.get("rplay") or []
    if not twitch_ok:
        twitch = previous.get("twitch") or []
    payload = {
        "cached_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "rplay_ok": bool(rplay_ok),
        "twitch_ok": bool(twitch_ok),
        "rplay": rplay,
        "twitch": twitch,
    }
    tmp = LIVE_CACHE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(LIVE_CACHE)


def _collect_rplay_hits(watch):
    hits = []
    streams = rplay_live_list()
    if streams is None:
        log("RPLAY 本轮未拿到列表（校验未通过），跳过，不误判下播")
        return hits, False
    by_oid = {w["oid"]: w["name"] for w in watch["rplay"]}
    for s in streams:
        oid = s.get("creatorOid")
        if oid in by_oid and s.get("streamState") == "live":
            key = f"rplay:{oid}:{s.get('oid') or s.get('_id') or s.get('streamStartTime')}"
            hits.append({"platform": "RPLAY",
                         "name": s.get("creatorNickname") or by_oid[oid],
                         "app_name": by_oid[oid],
                         "live_name": s.get("creatorNickname") or "",
                         "title": s.get("title") or "",
                         "viewers": s.get("viewerCount"),
                         "key": key, "creator_oid": oid, "url": f"https://rplay.live/live/{oid}"})
    return hits, True


def _collect_twitch_hits(watch):
    hits = []
    lives, twitch_ok = twitch_live(watch["twitch"])
    for h in lives:
        h["platform"] = "Twitch"
        hits.append(h)
    return hits, twitch_ok


def check_once(watch, daily, notify=True):
    hits = []
    rplay_ok = False
    twitch_ok = False
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_rplay = pool.submit(_collect_rplay_hits, watch)
        fut_twitch = pool.submit(_collect_twitch_hits, watch)
        try:
            rplay_hits, rplay_ok = fut_rplay.result()
            hits.extend(rplay_hits)
        except Exception as e:  # noqa: BLE001
            log(f"RPLAY 检查失败: {e}")
        try:
            twitch_hits, twitch_ok = fut_twitch.result()
            hits.extend(twitch_hits)
        except Exception as e:  # noqa: BLE001
            log(f"Twitch 检查失败: {e}")

    new_hits = []
    for h in hits:
        log(f"在播 {h['platform']} {h['name']} {h['viewers']}人 {h['title'][:60]}")
        if already_notified_today(daily, h):
            continue
        new_hits.append(h)
        if notify:
            app_name = (h.get("app_name") or "").strip()
            live_name = (h.get("live_name") or "").strip()
            if app_name and live_name and app_name.lower() != live_name.lower():
                name_block = f"App用户名：{app_name}\n直播昵称：{live_name}"
            else:
                name_block = f"App用户名：{app_name or live_name or h['name']}"
            text = (f"🔴 {h['platform']} 开播\n{name_block}\n{h['title']}\n"
                    f"观看 {h['viewers']} 人\n{h['url']}")
            try:
                if tg_send(text):
                    mark_notified_today(daily, h)
                    log(f"已通知 {h['name']}")
                else:
                    log(f"TG 发送返回非 ok: {h['name']}")
            except Exception as e:  # noqa: BLE001
                log(f"TG 发送失败 {h['name']}: {e}")
    if notify and new_hits:
        enqueue_mispeaker(new_hits, log)
    try:
        save_live_cache(hits, rplay_ok, twitch_ok)
    except Exception as e:  # noqa: BLE001
        log(f"写入直播缓存失败: {e}")
    if not rplay_ok or not twitch_ok:
        log(f"本轮检查未完整成功 rplay_ok={rplay_ok} twitch_ok={twitch_ok}")
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="只查一轮")
    ap.add_argument("--no-notify", action="store_true", help="只更新缓存，不发送通知")
    ap.add_argument("--test-tg", action="store_true", help="发一条 TG 测试消息")
    ap.add_argument("--test-mispeaker", action="store_true", help="向小爱音箱发送一条短测试播报")
    ap.add_argument("--interval", type=int, default=0, help="固定轮询秒数；0 表示按分时段策略")
    args = ap.parse_args()
    watch = json.loads((BASE / "watchlist.json").read_text(encoding="utf-8"))
    if args.test_tg:
        print("TG ok" if tg_send("✅ 开播提醒脚本测试：TG 通道正常") else "TG 失败")
        return
    if args.test_mispeaker:
        ok, info = test_mispeaker("开播提醒测试")
        print("mispeaker ok" if ok else f"mispeaker failed: {info}")
        return
    daily = load_daily()
    if args.once:
        check_once(watch, daily, notify=not args.no_notify)
        if not args.no_notify:
            wait_mispeaker(12.0)
        return
    if not acquire_lock(WATCHER_MUTEX):
        return
    maybe_prerenew_pass()
    while True:
        try:
            reloaded = json.loads((BASE / "watchlist.json").read_text(encoding="utf-8-sig"))
            if not isinstance(reloaded, dict) or not isinstance(reloaded.get("rplay"), list) or not isinstance(reloaded.get("twitch"), list):
                raise ValueError("invalid watchlist")
            watch = reloaded
        except (OSError, ValueError) as e:
            log(f"名单读取失败，本轮继续使用上次名单: {e}")
        daily = load_daily()
        maybe_prerenew_pass()
        check_once(watch, daily)
        profile = current_poll_profile()
        interval = max(60, args.interval) if args.interval else current_poll_interval()
        write_watcher_status(interval, profile if not args.interval else "fixed")
        sleep_with_prerenew(interval)


if __name__ == "__main__":
    main()
