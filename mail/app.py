#!/usr/bin/env python3
"""邮箱页：IMAP 拉 QQ 邮箱，本地 HTTP 服务，新邮件 Telegram 提醒。零依赖。"""
import imaplib, email, json, os, re, sys, threading, time, html, select as socket_select, urllib.request, urllib.parse, base64, hashlib, hmac, secrets
from collections import OrderedDict
from email.header import decode_header
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from email.utils import parsedate_to_datetime, formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE = Path(__file__).parent
CFG_PATH = BASE / "config.json"
cfg_lock = threading.Lock()

def read_cfg():
    if CFG_PATH.exists():
        return json.loads(CFG_PATH.read_text(encoding="utf-8"))
    return {}

def write_cfg(data):
    CFG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(CFG_PATH, 0o600)
    except Exception:
        pass

CFG = read_cfg()
EMAIL = CFG.get("email", "2979509783@qq.com")
from auth_store import load_auth, save_auth
AUTH = load_auth()
TG_TOKEN = CFG.get("tg_token", "")
TG_CHAT = CFG.get("tg_chat_id", "")
PORT = int(CFG.get("port", 8899))
HOST = CFG.get("host", "127.0.0.1")
TOKEN = CFG.get("token", "")
WEBHOOK_URL = (CFG.get("webhook_url") or "").strip()
WEBHOOK_APP_ID = (CFG.get("webhook_app_id") or "").strip()
WEBHOOK_APP_KEY = (CFG.get("webhook_app_key") or "").strip()
STATE = BASE / "state.json"
PAGE_SIZE = int(CFG.get("page_size", 40))

def apply_cfg(data):
    global CFG, EMAIL, AUTH, TG_TOKEN, TG_CHAT, TOKEN, WEBHOOK_URL, WEBHOOK_APP_ID, WEBHOOK_APP_KEY
    CFG = data
    EMAIL = CFG.get("email", EMAIL)
    AUTH = load_auth()
    TG_TOKEN = CFG.get("tg_token", "")
    TG_CHAT = CFG.get("tg_chat_id", "")
    TOKEN = CFG.get("token", "")
    WEBHOOK_URL = (CFG.get("webhook_url") or "").strip()
    WEBHOOK_APP_ID = (CFG.get("webhook_app_id") or "").strip()
    WEBHOOK_APP_KEY = (CFG.get("webhook_app_key") or "").strip()
FOLDERS = {
    "INBOX": "INBOX",
    "Sent Messages": "Sent Messages",
    "Junk": "Junk",
    "Deleted Messages": "Deleted Messages",
    "Archive": "Archive",
}
STATIC = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

cache = {"mails": [], "updated": 0, "error": "", "unread": 0, "total": 0}
lock = threading.Lock()
imap_lock = threading.Lock()
_cache = OrderedDict()
_CACHE_MAX = 100
_conn = None

def dec(s):
    if not s:
        return ""
    out = []
    for part, cs in decode_header(s):
        out.append(part.decode(cs if cs and cs.lower() not in ("unknown-8bit", "x-unknown") else "utf-8", "replace") if isinstance(part, bytes) else part)
    return "".join(out).strip()

def html_to_text(rich):
    rich = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", rich)
    rich = re.sub(r"(?is)<!--.*?-->", " ", rich)
    rich = re.sub(r"(?i)<br\s*/?>", "\n", rich)
    rich = re.sub(r"(?i)</p>", "\n", rich)
    rich = re.sub(r"<[^>]+>", " ", rich)
    rich = html.unescape(rich)
    rich = re.sub(r"[ \t]+", " ", rich)
    rich = re.sub(r"\n{3,}", "\n\n", rich)
    return rich.strip()

def body_text(msg):
    plain, rich = "", ""
    parts = msg.walk() if msg.is_multipart() else [msg]
    for p in parts:
        ct = p.get_content_type()
        if ct not in ("text/plain", "text/html"):
            continue
        try:
            payload = p.get_payload(decode=True) or b""
            text = payload.decode((p.get_content_charset() or "utf-8") if (p.get_content_charset() or "").lower() not in ("unknown-8bit", "x-unknown") else "utf-8", "replace")
        except Exception:
            continue
        if ct == "text/plain" and not plain:
            plain = text
        if ct == "text/html" and not rich:
            rich = text
    links = re.findall(r"""(?i)href=["'](https?://[^"']+)["']""", rich) if rich else []
    if rich:
        cleaned = html_to_text(rich)
        if cleaned:
            extra = [u for u in dict.fromkeys(links) if u not in cleaned]
            return cleaned + (("\n\n" + "\n".join(extra[:20])) if extra else "")
    return plain.strip()

def mail_src(msg):
    blob = " ".join(dec(msg.get(h, "")) for h in ("To", "Delivered-To", "X-Original-To", "X-Forwarded-For", "X-Forwarded-To", "Sender")).lower()
    if "gmail.com" in blob or "googlemail.com" in blob:
        return "Gmail 转发"
    if "jarin.online" in blob:
        return "a@jarin.online"
    return "QQ 邮箱"

def extract_code(subject, text):
    blob = f"{subject} {text}"
    m = re.search(r"(?:验证码|校验码|动态码|code|otp)[^\d]{0,16}(\d{4,8})", blob, re.I)
    if m:
        return m.group(1)
    m = re.search(r"(?:验证码|校验码|code)[^\d]{0,16}(\d{3}\s\d{3})", blob, re.I)
    return m.group(1).replace(" ", "") if m else ""

def mailbox(name):
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'

def connect():
    global _conn
    try:
        if _conn:
            _conn.noop()
            return _conn
    except Exception:
        _conn = None
    m = imaplib.IMAP4_SSL("imap.qq.com", 993, timeout=30)
    m.login(EMAIL, AUTH)
    _conn = m
    return m

def ensure_folder(m, name):
    typ, _ = m.select(mailbox(name), readonly=True)
    if typ == "OK":
        return
    m.create(mailbox(name))

def parse_flags(raw):
    if not raw or not raw[0]:
        return ""
    meta = raw[0][0] if isinstance(raw[0], tuple) else raw[0]
    return meta.decode(errors="ignore") if isinstance(meta, bytes) else str(meta)

def search_atom(value):
    raw = value.encode("utf-8")
    if all(32 <= b < 127 and b not in (34, 92) for b in raw) and " " not in value:
        return value
    return raw

def uid_search(m, query="", filt="all"):
    criteria = []
    if filt == "unread":
        criteria.append("UNSEEN")
    elif filt == "starred":
        criteria.append("FLAGGED")
    q = (query or "").strip()
    if q:
        atom = search_atom(q)
        charset = ["CHARSET", "UTF-8"] if isinstance(atom, bytes) or not q.isascii() else []
        criteria.extend(charset + ["OR", "OR", "SUBJECT", atom, "FROM", atom, "BODY", atom])
    if not criteria:
        criteria = ["ALL"]
    typ, data = m.uid("SEARCH", *criteria)
    if typ != "OK":
        return []
    return data[0].split() if data and data[0] else []

def parse_mail(folder, uid, flags, payload):
    msg = email.message_from_bytes(payload)
    frm = dec(msg.get("From", ""))
    name = re.sub(r"<[^>]+>", "", frm).strip().strip('"') or frm
    addr = (re.search(r"<([^>]+)>", frm) or [None, frm])[1]
    try:
        dt = parsedate_to_datetime(msg.get("Date", ""))
        ts = dt.timestamp()
    except Exception:
        ts = 0
    text = body_text(msg)
    subject = dec(msg.get("Subject", "(无主题)"))
    to_raw = dec(msg.get("To", ""))
    return {
        "id": uid.decode() if isinstance(uid, bytes) else str(uid),
        "from": name, "addr": addr, "to": to_raw,
        "subject": subject, "ts": ts, "unread": "\\Seen" not in flags,
        "preview": re.sub(r"\s+", " ", text)[:120],
        "body": text[:40000],
        "code": extract_code(subject, text),
        "flagged": "\\Flagged" in flags,
        "src": mail_src(msg),
        "folder": folder,
        "attachments": [dec(part.get_filename() or "") for part in msg.walk() if part.get_filename()],
    }

def fetch_page(folder="INBOX", offset=0, limit=PAGE_SIZE, query="", filt="all"):
    if not AUTH:
        return [], 0, "未配置授权码"
    folder = FOLDERS.get(folder, "INBOX")
    offset = max(0, int(offset or 0))
    limit = min(80, max(1, int(limit or PAGE_SIZE)))
    with imap_lock:
        m = connect()
        typ, _ = m.select(mailbox(folder), readonly=True)
        if typ != "OK":
            if folder == "Archive":
                return [], 0, ""
            return [], 0, f"无法打开文件夹 {folder}"
        ids = uid_search(m, query, filt)
        ids = ids[::-1]
        total = len(ids)
        page = ids[offset:offset + limit]
        mails = []
        for uid in page:
            key = (folder, uid)
            if key in _cache:
                _cache.move_to_end(key)
                mails.append(_cache[key])
                continue
            _, raw = m.uid("FETCH", uid, "(FLAGS BODY.PEEK[])")
            flags = parse_flags(raw)
            try:
                payload = raw[0][1] if raw and raw[0] and isinstance(raw[0], tuple) else b""
                item = parse_mail(folder, uid, flags, payload)
            except Exception:
                continue
            mails.append(item)
            _cache[key] = item
            _cache.move_to_end(key)
            while len(_cache) > _CACHE_MAX:
                _cache.popitem(last=False)
        return mails, total, ""

def fetch_bytes(folder, uid, filename):
    folder = FOLDERS.get(folder, folder)
    with imap_lock:
        m = connect()
        typ, _ = m.select(mailbox(folder), readonly=True)
        if typ != "OK":
            raise RuntimeError(f"无法打开文件夹 {folder}")
        _, raw = m.uid("FETCH", uid, "(BODY.PEEK[])")
        payload = raw[0][1] if raw and raw[0] and isinstance(raw[0], tuple) else b""
        msg = email.message_from_bytes(payload)
        for part in msg.walk():
            name = dec(part.get_filename() or "")
            if name == filename:
                return part.get_payload(decode=True) or b"", part.get_content_type() or "application/octet-stream"
    raise FileNotFoundError(filename)

POLL_INTERVAL = 2
poll_wakeup = threading.Event()
_inbox_validity = None

def _load_inbox_message(m, uid):
    key = ("INBOX", uid)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    typ, raw = m.uid("FETCH", uid, "(FLAGS BODY.PEEK[] INTERNALDATE)")
    if typ != "OK":
        return None
    try:
        parts = [part for part in (raw or []) if isinstance(part, tuple) and isinstance(part[1], bytes)]
        if not parts:
            return None
        item = parse_mail("INBOX", uid, parse_flags(raw), parts[0][1])
    except Exception:
        return None
    _cache[key] = item
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return item

def _set_flags(item, flags):
    item["unread"] = "\\Seen" not in flags.split()
    item["flagged"] = "\\Flagged" in flags.split()

def refresh_cache(pending=None, deliver=None):
    """只读取收件箱最新一页，不再每轮获取全部邮件的 UID。"""
    global _inbox_validity
    if not AUTH:
        mails, total, err = [], 0, "未配置授权码"
    else:
        loaded = {}
        entries = []
        immediate = []
        err = ""
        with imap_lock:
            m = connect()
            typ, data = m.select('"INBOX"', readonly=True)
            if typ != "OK":
                total = 0
                err = "无法打开文件夹 INBOX"
            else:
                total = int((data or [0])[0] or 0)
                validity = m.untagged_responses.get("UIDVALIDITY")
                if validity:
                    current_validity = validity[-1]
                    if _inbox_validity is not None and _inbox_validity != current_validity:
                        for key in list(_cache):
                            if key[0] == "INBOX":
                                _cache.pop(key, None)
                    _inbox_validity = current_validity
                if total:
                    first_seq = max(1, total - PAGE_SIZE + 1)
                    typ, raw = m.fetch(f"{first_seq}:{total}", "(UID FLAGS)")
                    if typ != "OK":
                        raise RuntimeError("无法获取收件箱最新邮件")
                    found = {}
                    for part in raw or []:
                        meta = part[0] if isinstance(part, tuple) else part
                        if not isinstance(meta, bytes):
                            continue
                        uid_match = re.search(rb"\bUID (\d+)\b", meta)
                        flags_match = re.search(rb"\bFLAGS \(([^)]*)\)", meta)
                        if uid_match:
                            found[uid_match.group(1)] = flags_match.group(1).decode(errors="ignore") if flags_match else ""
                    entries = sorted(found.items(), key=lambda pair: int(pair[0]), reverse=True)[:PAGE_SIZE]
                    if not entries:
                        raise RuntimeError("收件箱最新邮件列表为空，稍后重试")
                for uid, flags in entries:
                    needs_notice = pending is not None and pending(uid.decode()) and "\\Seen" not in flags.split()
                    if ("INBOX", uid) in _cache or needs_notice:
                        item = _load_inbox_message(m, uid)
                        if item is not None:
                            _set_flags(item, flags)
                            loaded[uid] = item
                            if needs_notice:
                                immediate.append(item)
        # 先发送新邮件提醒，再下载其余未缓存的邮件；网络推送不占用 IMAP 锁。
        if deliver:
            for item in immediate:
                deliver(item)
        missing = [(uid, flags) for uid, flags in entries if uid not in loaded]
        if missing:
            with imap_lock:
                m = connect()
                typ, _ = m.select('"INBOX"', readonly=True)
                if typ != "OK":
                    raise RuntimeError("无法打开文件夹 INBOX")
                for uid, flags in missing:
                    item = _load_inbox_message(m, uid)
                    if item is not None:
                        _set_flags(item, flags)
                        loaded[uid] = item
        mails = [loaded[uid] for uid, _ in entries if uid in loaded]
    with lock:
        cache.update(mails=mails, updated=time.time(), error=err, total=total,
                     unread=sum(1 for x in mails if x["unread"]))
    return mails, err

def cached_list(folder, offset, limit, query, filt):
    if folder not in ("INBOX", "") or offset or query or filt not in ("", "all"):
        return None
    with lock:
        if not cache["updated"]:
            return None
        mails = list(cache["mails"][:limit])
        return mails, cache["total"] or len(cache["mails"]), cache["error"]

def speak_endpoint(url):
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    return url if url.endswith("/speak") else url + "/speak"

def push_speak(text):
    url = speak_endpoint(WEBHOOK_URL)
    if not (url and WEBHOOK_APP_ID and WEBHOOK_APP_KEY and text):
        return False, "未配置播报服务"
    body = json.dumps({"text": text[:1000]}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(18)
    message = b"POST\n/speak\n" + timestamp.encode("ascii") + b"\n" + nonce.encode("ascii") + b"\n" + body
    signature = hmac.new(WEBHOOK_APP_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={
            "Content-Type": "application/json",
            "X-App-Id": WEBHOOK_APP_ID,
            "X-Timestamp": timestamp,
            "X-Nonce": nonce,
            "X-Signature": signature,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
            if resp.status in (200, 202) and payload.get("ok", True):
                return True, ""
            return False, payload.get("error") or f"HTTP {resp.status}"
    except Exception as e:
        return False, str(e)

def format_speak_code(code):
    digits = dict(zip("0123456789", "零一二三四五六七八九"))
    chars = [c for c in str(code).strip() if not c.isspace() and c not in "-—"]
    return "，".join(digits.get(c, c.upper()) for c in chars)

def otp_speech(code):
    spoken = format_speak_code(code)
    return f"收到验证码，{spoken}。再读一遍，{spoken}"

def push_code(code):
    text = otp_speech(code)
    ok, err = push_speak(text)
    print("验证码推送", "成功" if ok else "失败", err, flush=True)
    return ok, err

def notify(mail):
    if mail.get("code"):
        push_code(mail["code"])
    if not (TG_TOKEN and TG_CHAT):
        return
    text = f"新邮件：{mail['from']}\n{mail['subject']}"
    if mail["code"]:
        text += f"\n验证码：{mail['code']}"
    data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data, timeout=15)
    except Exception:
        pass

class _IdleFile:
    """保留已读入缓冲的数据，避免 IDLE 等待时遗漏缓冲区内的服务器通知。"""
    def __init__(self, sock):
        self.sock = sock
        self.buffer = bytearray()

    def readline(self, limit=-1):
        while True:
            index = self.buffer.find(b"\n")
            if index >= 0:
                size = index + 1
                break
            if limit and limit > 0 and len(self.buffer) >= limit:
                size = limit
                break
            data = self.sock.recv(65536)
            if not data:
                size = len(self.buffer)
                break
            self.buffer.extend(data)
        out = bytes(self.buffer[:size])
        del self.buffer[:size]
        return out

    def read(self, size=-1):
        while size < 0 or len(self.buffer) < size:
            data = self.sock.recv(65536 if size < 0 else size - len(self.buffer))
            if not data:
                break
            self.buffer.extend(data)
        size = len(self.buffer) if size < 0 else size
        out = bytes(self.buffer[:size])
        del self.buffer[:size]
        return out

    def close(self):
        pass

def idle_watch():
    backoff = 5
    while True:
        m = None
        try:
            email_value, auth_value = EMAIL, AUTH
            if not auth_value:
                time.sleep(5)
                continue
            m = imaplib.IMAP4_SSL("imap.qq.com", 993, timeout=30)
            original_file = m.file
            m.file = _IdleFile(m.sock)
            original_file.close()
            m.login(email_value, auth_value)
            typ, capabilities = m.capability()
            caps = b" ".join(x for x in capabilities if isinstance(x, bytes)).upper().split()
            if typ != "OK" or b"IDLE" not in caps:
                print("IMAP 不支持 IDLE，使用定时轮询", flush=True)
                return
            while (email_value, auth_value) == (EMAIL, AUTH):
                typ, _ = m.select('"INBOX"', readonly=True)
                if typ != "OK":
                    raise RuntimeError("IDLE 无法打开收件箱")
                tag = m._new_tag()
                m.send(tag + b" IDLE\r\n")
                while True:
                    line = m.readline()
                    if not line:
                        raise ConnectionError("IDLE 连接已关闭")
                    if line.startswith(b"+"):
                        break
                    if line.startswith(tag + b" "):
                        raise RuntimeError("IMAP 拒绝 IDLE")
                backoff = 5
                poll_wakeup.set()
                started = time.monotonic()
                ended = False
                while time.monotonic() - started < 20 * 60 and (email_value, auth_value) == (EMAIL, AUTH):
                    if m.file.buffer or m.sock.pending() or socket_select.select([m.sock], [], [], 1)[0]:
                        line = m.readline()
                        if not line:
                            raise ConnectionError("IDLE 连接已关闭")
                        if line.startswith(b"* BYE"):
                            raise ConnectionError("IMAP 服务器结束 IDLE")
                        if line.startswith(tag + b" "):
                            ended = True
                            break
                        if re.match(rb"\* \d+ (EXISTS|EXPUNGE|FETCH)\b", line, re.I):
                            poll_wakeup.set()
                if not ended:
                    m.send(b"DONE\r\n")
                    while True:
                        line = m.readline()
                        if not line:
                            raise ConnectionError("IDLE 连接已关闭")
                        if line.startswith(tag + b" "):
                            break
        except Exception as e:
            print("IDLE 连接异常，定时轮询继续:", type(e).__name__, flush=True)
        finally:
            if m is not None:
                try:
                    m.shutdown()
                except Exception:
                    pass
        time.sleep(backoff)
        backoff = min(backoff * 2, 60)

def poll():
    seen = set(json.loads(STATE.read_text(encoding="utf-8")).get("seen", [])) if STATE.exists() else set()
    first = not seen
    while True:
        poll_wakeup.clear()
        started = time.monotonic()
        def deliver(mail):
            if mail["id"] in seen:
                return
            # 先记录，后续刷新失败时也不重复播报。
            seen.add(mail["id"])
            print("发现新邮件 UID", mail["id"], "距本轮开始 %.3f 秒" % (time.monotonic() - started), flush=True)
            notify(mail)
        try:
            mails, err = refresh_cache(
                pending=lambda uid: not first and uid not in seen,
                deliver=deliver,
            )
            elapsed = time.monotonic() - started
            if err or elapsed >= 2:
                print("拉取", len(mails), "封", "耗时 %.3f 秒" % elapsed, err, flush=True)
            if mails and not first:
                # 第二次补取成功的新邮件也不能漏掉提醒。
                for mail in mails:
                    if mail["id"] not in seen and mail["unread"]:
                        deliver(mail)
            if mails:
                seen = {x["id"] for x in mails}
                STATE.write_text(json.dumps({"seen": list(seen)}))
                first = False
        except Exception as e:
            with lock:
                cache["error"] = str(e)
            print("拉取失败:", e, flush=True)
        poll_wakeup.wait(POLL_INTERVAL)

def drop_cache(folder, uid):
    key_uid = uid.encode() if isinstance(uid, str) else uid
    _cache.pop((folder, key_uid), None)

def build_message(body):
    to = (body.get("to") or "").strip()
    cc = (body.get("cc") or "").strip()
    subject = body.get("subject", "")
    text = body.get("body", "")
    files = body.get("attachments") or []
    if files:
        msg = MIMEMultipart()
        msg.attach(MIMEText(text, "plain", "utf-8"))
        total = 0
        for item in files:
            raw = base64.b64decode(item.get("data") or "")
            total += len(raw)
            if total > 15 * 1024 * 1024:
                raise RuntimeError("附件总大小不能超过 15MB")
            part = MIMEBase("application", "octet-stream")
            part.set_payload(raw)
            encoders.encode_base64(part)
            filename = item.get("name") or "attachment"
            part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", filename))
            msg.attach(part)
    else:
        msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = EMAIL
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Date"] = formatdate(localtime=True)
    return msg, [x.strip() for x in (to + "," + cc).split(",") if x.strip()]

def save_sent(msg):
    with imap_lock:
        m = connect()
        ensure_folder(m, "Sent Messages")
        m.append(mailbox("Sent Messages"), "\\Seen", imaplib.Time2Internaldate(time.time()), msg.as_bytes())

class MailServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        err = sys.exc_info()[1]
        if isinstance(err, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def authorized(self):
        if not TOKEN:
            return True
        header = self.headers.get("Authorization", "")
        query = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        cookie = ""
        for part in (self.headers.get("Cookie") or "").split(";"):
            if part.strip().startswith("mail_token="):
                cookie = part.strip().split("=", 1)[1]
        return header == "Bearer " + TOKEN or query == TOKEN or cookie == TOKEN
    def send_json(self, obj, code=200):
        payload = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return
    def send_file(self, path):
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", STATIC.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return
    def do_POST(self):
        if not self.authorized():
            self.send_json({"ok": False, "error": "未授权"}, 401)
            return
        import smtplib
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length > 22 * 1024 * 1024:
            self.send_json({"ok": False, "error": "请求过大"}, 413)
            return
        body = json.loads(self.rfile.read(length) or b"{}")
        ok, err = True, ""
        try:
            if self.path.startswith("/api/action"):
                folder = FOLDERS.get(body.get("folder") or "INBOX", "INBOX")
                uid = str(body["id"])
                act = body["action"]
                with imap_lock:
                    m = connect()
                    typ, _ = m.select(mailbox(folder))
                    if typ != "OK":
                        raise RuntimeError(f"无法打开文件夹 {folder}")
                    if act == "read":
                        m.uid("STORE", uid, "+FLAGS", "\\Seen")
                    elif act == "unread":
                        m.uid("STORE", uid, "-FLAGS", "\\Seen")
                    elif act == "star":
                        m.uid("STORE", uid, "+FLAGS", "\\Flagged")
                    elif act == "unstar":
                        m.uid("STORE", uid, "-FLAGS", "\\Flagged")
                    elif act == "delete":
                        ensure_folder(m, "Deleted Messages")
                        m.select(mailbox(folder))
                        m.uid("COPY", uid, mailbox("Deleted Messages"))
                        m.uid("STORE", uid, "+FLAGS", "\\Deleted")
                        m.expunge()
                    elif act == "archive":
                        ensure_folder(m, "Archive")
                        m.select(mailbox(folder))
                        m.uid("COPY", uid, mailbox("Archive"))
                        m.uid("STORE", uid, "+FLAGS", "\\Deleted")
                        m.expunge()
                    elif act == "spam":
                        m.uid("COPY", uid, mailbox("Junk"))
                        m.uid("STORE", uid, "+FLAGS", "\\Deleted")
                        m.expunge()
                    elif act == "restore":
                        m.uid("COPY", uid, mailbox("INBOX"))
                        m.uid("STORE", uid, "+FLAGS", "\\Deleted")
                        m.expunge()
                    else:
                        raise RuntimeError("未知操作")
                drop_cache(folder, uid)
                if folder == "INBOX":
                    refresh_cache()
            elif self.path.startswith("/api/settings"):
                with cfg_lock:
                    data = read_cfg()
                    if "webhook_url" in body:
                        data["webhook_url"] = str(body.get("webhook_url") or "").strip()
                    if "webhook_app_id" in body:
                        data["webhook_app_id"] = str(body.get("webhook_app_id") or "").strip()
                    key = str(body.get("webhook_app_key") or "").strip()
                    if key:
                        data["webhook_app_key"] = key
                    if "email" in body:
                        email_value = str(body.get("email") or "").strip()
                        if email_value:
                            data["email"] = email_value
                    if body.get("auth_code"):
                        save_auth(str(body.get("auth_code")).strip())
                        data.pop("auth_code", None)
                    write_cfg(data)
                    apply_cfg(data)
                    global _conn
                    with imap_lock:
                        try:
                            if _conn:
                                _conn.logout()
                        except Exception:
                            pass
                        _conn = None
                        _cache.clear()
                    with lock:
                        cache.update(mails=[], updated=0, error="", unread=0, total=0)
            elif self.path.startswith("/api/speak-test"):
                ok_speak, err_speak = push_speak("邮箱验证码推送测试")
                if not ok_speak:
                    raise RuntimeError(err_speak or "推送失败")
            elif self.path.startswith("/api/send"):
                msg, recipients = build_message(body)
                if not recipients:
                    raise RuntimeError("请填写收件人")
                with smtplib.SMTP_SSL("smtp.qq.com", 465, timeout=30) as sv:
                    sv.login(EMAIL, AUTH)
                    sv.send_message(msg, to_addrs=recipients)
                try:
                    save_sent(msg)
                except Exception:
                    pass
            else:
                raise RuntimeError("未知接口")
        except Exception as e:
            ok, err = False, str(e)
        self.send_json({"ok": ok, "error": err})
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/") and not self.authorized():
            self.send_json({"ok": False, "error": "未授权"}, 401)
            return
        qs = parse_qs(parsed.query)
        if parsed.path.startswith("/api/settings"):
            with cfg_lock:
                data = read_cfg()
            self.send_json({
                "ok": True,
                "webhook_url": data.get("webhook_url") or WEBHOOK_URL,
                "webhook_app_id": data.get("webhook_app_id") or WEBHOOK_APP_ID,
                "webhook_app_key_set": bool(data.get("webhook_app_key") or WEBHOOK_APP_KEY),
                "auth_ready": bool(AUTH),
                "email": data.get("email") or EMAIL,
                "platform": "windows" if os.name == "nt" else "linux",
            })
            return
        if parsed.path.startswith("/api/attach"):
            folder = (qs.get("folder") or ["INBOX"])[0]
            uid = (qs.get("id") or [""])[0]
            name = (qs.get("name") or [""])[0]
            try:
                data, ctype = fetch_bytes(folder, uid, name)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)}, 404)
            return
        if parsed.path.startswith("/api/list") or parsed.path.startswith("/api/mails") or parsed.path.startswith("/api/trash"):
            folder = (qs.get("folder") or ["INBOX"])[0]
            if parsed.path.startswith("/api/trash") and "folder" not in qs:
                folder = "Deleted Messages"
            query = (qs.get("q") or [""])[0]
            filt = (qs.get("filter") or ["all"])[0]
            offset = (qs.get("offset") or ["0"])[0]
            limit = (qs.get("limit") or [str(PAGE_SIZE)])[0]
            try:
                cached = cached_list(folder, int(offset or 0), int(limit or PAGE_SIZE), query, filt)
                if cached:
                    mails, total, err = cached
                else:
                    mails, total, err = fetch_page(folder, offset, limit, query, filt)
            except Exception as e:
                mails, total, err = [], 0, str(e)
            unread = sum(1 for x in mails if x.get("unread"))
            self.send_json({
                "mails": mails, "total": total, "offset": int(offset or 0),
                "limit": int(limit or PAGE_SIZE), "has_more": int(offset or 0) + len(mails) < total,
                "unread": unread, "error": err,
            })
            return
        rel = parsed.path.lstrip("/")
        if rel.startswith("src/"):
            target = (BASE / rel).resolve()
            if str(target).startswith(str((BASE / "src").resolve())) and target.is_file():
                self.send_file(target)
                return
        payload = (BASE / "index.html").read_text(encoding="utf-8").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

if __name__ == "__main__":
    print("邮箱页 http://%s:%d  授权码:%s" % (HOST, PORT, "已加载" if AUTH else "未加载"), flush=True)
    server = MailServer((HOST, PORT), H)
    threading.Thread(target=poll, daemon=True).start()
    threading.Thread(target=idle_watch, daemon=True).start()
    server.serve_forever()
