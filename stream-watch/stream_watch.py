#!/usr/bin/env python3
"""RPLAY + Twitch 开播提醒 -> Telegram。无需登录任一平台。
RPLAY: livestreams 接口需 x-browser-pass（Turnstile 换取，约1小时有效）。
  平时用缓存 pass 纯 HTTP 轮询；pass 失效时才开 Playwright Chromium 续期。
Twitch: 公开 GQL（网页端 Client-ID），批量查 stream。
去重: state.json 记录已通知场次，同一场只通知一次。
"""
import argparse, json, os, sys, time, urllib.request, urllib.parse, gzip
from pathlib import Path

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


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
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


def http_json(url, data=None, headers=None, timeout=20):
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
        RPLAY_URL, headers={"x-browser-pass": pass_value, "platform-type": "rplay"})
    if headers.get("x-browser-check") == "required":
        return None
    return data if isinstance(data, list) else None


def _save_pass(pass_value, expires):
    expires = int(expires or 3600)
    PASS_FILE.write_text(json.dumps(
        {"pass": pass_value, "renew_at": time.time() + expires - 120}),
        encoding="utf-8")
    log(f"RPLAY pass 已续期，有效约 {expires}s")


def rplay_renew_via_browser():
    """用本机真实 Chrome 打开直播页，等页面自己过 Turnstile 并请求直播列表。
    页面没有自己发出请求时，再用 retry:auto 显式执行一次 Turnstile。返回 list 或 None。"""
    try:
        from patchright.sync_api import sync_playwright
    except ImportError:
        from playwright.sync_api import sync_playwright
    fallback_js = r"""
    async () => {
      if (!window.turnstile) {
        await new Promise((res, rej) => {
          const s = document.createElement('script');
          s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
          s.onload = res; s.onerror = rej; document.head.appendChild(s);
        });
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
        captured = {"pass": None, "expires": None, "data": None, "check": None}
        try:
            with sync_playwright() as p:
                kw = dict(headless=False, locale="ko-KR", timezone_id="Asia/Seoul",
                          no_viewport=True,
                          args=["--window-position=-32000,-32000", "--window-size=1280,800"])
                ctx = None
                launch_err = None
                for channel in ("chrome", "msedge", None):
                    try:
                        if channel:
                            ctx = p.chromium.launch_persistent_context(
                                profile, channel=channel, **kw)
                        else:
                            ctx = p.chromium.launch_persistent_context(profile, **kw)
                        log(f"RPLAY 续期浏览器: {channel or 'chromium'} headless={headless}")
                        break
                    except Exception as e:  # noqa: BLE001
                        launch_err = e
                        ctx = None
                if ctx is None:
                    raise launch_err or RuntimeError("browser launch failed")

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
                        if "/live/livestreams" in url and resp.status == 200:
                            try:
                                data = resp.json()
                            except Exception:
                                data = None
                            if isinstance(data, list) and headers.get("x-browser-check") != "required":
                                captured["data"] = data
                    except Exception:
                        pass

                ctx.on("response", on_response)
                ctx.add_init_script(
                    "try{localStorage.setItem('regionalSfwBypass','true')}catch(e){}")
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto("https://rplay.live/p/live",
                          wait_until="domcontentloaded", timeout=60000)
                try:
                    real_ua = page.evaluate("() => navigator.userAgent")
                    if real_ua:
                        UA_FILE.write_text(real_ua, encoding="utf-8")
                except Exception:
                    pass
                deadline = time.time() + 30
                while time.time() < deadline:
                    if captured["data"] is not None and captured["pass"]:
                        break
                    page.wait_for_timeout(500)
                if captured["data"] is not None:
                    if captured["pass"]:
                        _save_pass(captured["pass"], captured["expires"])
                    ctx.close()
                    return captured["data"]
                if captured["pass"]:
                    _save_pass(captured["pass"], captured["expires"])
                    ctx.close()
                    data = rplay_fetch_with_pass(captured["pass"])
                    if data is not None:
                        log(f"RPLAY 全站直播 {len(data)} 场（浏览器 pass + HTTP）")
                        return data
                    last_err = f"headless={headless} 已拿到 pass 但 HTTP 列表失败"
                    log(f"RPLAY 浏览器续期未成功: {last_err}")
                    continue
                out = page.evaluate(fallback_js)
                ctx.close()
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
        log(f"RPLAY 浏览器续期未成功: {last_err}")
    return None


def rplay_live_list():
    if PASS_FILE.exists():
        try:
            saved = json.loads(PASS_FILE.read_text(encoding="utf-8"))
            if time.time() < saved.get("renew_at", 0):
                data = rplay_fetch_with_pass(saved["pass"])
                if data is not None:
                    return data
        except Exception as e:  # noqa: BLE001
            log(f"RPLAY 缓存 pass 读取失败: {e}")
    return rplay_renew_via_browser()


# ---------------- Twitch ----------------
def twitch_live(watch):
    out = []
    for start in range(0, len(watch), 10):  # GQL 批量过大返回 400，分片
        chunk = watch[start:start + 10]
        parts = [f'u{i}:user(login:"{w["login"]}")'
                 "{login displayName stream{id title viewersCount createdAt}}"
                 for i, w in enumerate(chunk)]
        query = "query{" + " ".join(parts) + "}"
        _, _, resp = http_json("https://gql.twitch.tv/gql", data={"query": query},
                               headers={"Client-ID": TWITCH_CLIENT_ID})
        data = resp.get("data") or {}
        for i, w in enumerate(chunk):
            u = data.get(f"u{i}")
            if u and u.get("stream"):
                s = u["stream"]
                out.append({"name": u.get("displayName") or w["name"],
                            "app_name": u["login"],
                            "live_name": u.get("displayName") or w["name"],
                            "login": u["login"], "title": s.get("title") or "",
                            "viewers": s.get("viewersCount"),
                            "key": f'twitch:{u["login"]}:{time.strftime("%Y-%m-%d")}',
                            "login_key": u["login"],
                            "url": f'https://www.twitch.tv/{u["login"]}'})
    return out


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


def in_watch_window(now=None):
    now = now or time.localtime()
    minutes = now.tm_hour * 60 + now.tm_min
    return (20 * 60 + 45) <= minutes < (23 * 60 + 30)



LIVE_CACHE = BASE / "live_cache.json"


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


def check_once(watch, daily, notify=True):
    hits = []
    rplay_ok = False
    twitch_ok = False
    # RPLAY
    try:
        streams = rplay_live_list()
        if streams is None:
            log("RPLAY 本轮未拿到列表（校验未通过），跳过，不误判下播")
        else:
            rplay_ok = True
            by_oid = {w["oid"]: w["name"] for w in watch["rplay"]}
            log(f"RPLAY 全站直播 {len(streams)} 场")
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
    except Exception as e:  # noqa: BLE001
        log(f"RPLAY 检查失败: {e}")
    # Twitch
    try:
        for h in twitch_live(watch["twitch"]):
            h["platform"] = "Twitch"
            hits.append(h)
        twitch_ok = True
    except Exception as e:  # noqa: BLE001
        log(f"Twitch 检查失败: {e}")

    for h in hits:
        log(f"在播 {h['platform']} {h['name']} {h['viewers']}人 {h['title'][:60]}")
        if already_notified_today(daily, h):
            continue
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
        else:
            mark_notified_today(daily, h)
    try:
        save_live_cache(hits, rplay_ok, twitch_ok)
    except Exception as e:  # noqa: BLE001
        log(f"写入直播缓存失败: {e}")
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="只查一轮")
    ap.add_argument("--test-tg", action="store_true", help="发一条 TG 测试消息")
    ap.add_argument("--interval", type=int, default=300)
    args = ap.parse_args()
    watch = json.loads((BASE / "watchlist.json").read_text(encoding="utf-8"))
    if args.test_tg:
        print("TG ok" if tg_send("✅ 开播提醒脚本测试：TG 通道正常") else "TG 失败")
        return
    daily = load_daily()
    interval = max(60, args.interval)
    if args.once:
        check_once(watch, daily)
        return
    if not in_watch_window():
        log("当前不在 20:45–23:30 监控时段，退出，不轮询")
        return
    while True:
        if not in_watch_window():
            clear_daily()
            log("已到 23:30，已清空当日通知记录并退出")
            return
        try:
            reloaded = json.loads((BASE / "watchlist.json").read_text(encoding="utf-8-sig"))
            if not isinstance(reloaded, dict) or not isinstance(reloaded.get("rplay"), list) or not isinstance(reloaded.get("twitch"), list):
                raise ValueError("invalid watchlist")
            watch = reloaded
        except (OSError, ValueError) as e:
            log(f"名单读取失败，本轮继续使用上次名单: {e}")
        daily = load_daily()
        check_once(watch, daily)
        if not in_watch_window():
            clear_daily()
            log("已到 23:30，已清空当日通知记录并退出")
            return
        now = time.localtime()
        end = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 23, 30, 0, 0, 0, -1))
        remain = end - time.time()
        time.sleep(max(1, min(interval, remain)))


if __name__ == "__main__":
    main()
