#!/usr/bin/env python3
"""授权码加密存储。Windows 用 DPAPI；Linux 用本机密钥加密 auth.bin。"""
import hashlib, hmac, json, os, secrets
from pathlib import Path

BASE = Path(__file__).parent
AUTH_PATH = BASE / "auth.bin"
KEY_PATH = BASE / "auth.key"
CFG_PATH = BASE / "config.json"
MAGIC = b"MAIL1"

def _chmod600(path):
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass

def _read_cfg():
    if CFG_PATH.exists():
        return json.loads(CFG_PATH.read_text(encoding="utf-8"))
    return {}

def _write_cfg(data):
    CFG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _chmod600(CFG_PATH)

def _windows_protect(data: bytes) -> bytes:
    import ctypes, ctypes.wintypes as wt
    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    inp = Blob(len(data), ctypes.create_string_buffer(data, len(data)))
    out = Blob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI 加密失败")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)

def _windows_unprotect(data: bytes) -> str:
    import ctypes, ctypes.wintypes as wt
    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    inp = Blob(len(data), ctypes.create_string_buffer(data, len(data)))
    out = Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI 解密失败")
    try:
        return ctypes.string_at(out.pbData, out.cbData).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)

def _load_or_create_key():
    if KEY_PATH.exists():
        key = KEY_PATH.read_bytes()
        if len(key) != 32:
            raise RuntimeError("auth.key 无效")
        return key
    key = secrets.token_bytes(32)
    KEY_PATH.write_bytes(key)
    _chmod600(KEY_PATH)
    return key

def _keystream(key, nonce, size):
    out = bytearray()
    counter = 0
    while len(out) < size:
        out.extend(hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest())
        counter += 1
    return bytes(out[:size])

def save_linux(code: str):
    key = _load_or_create_key()
    nonce = secrets.token_bytes(16)
    raw = code.encode("utf-8")
    cipher = bytes(a ^ b for a, b in zip(raw, _keystream(key, nonce, len(raw))))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    AUTH_PATH.write_bytes(MAGIC + nonce + mac + cipher)
    _chmod600(AUTH_PATH)

def load_linux() -> str:
    if not AUTH_PATH.exists() or not KEY_PATH.exists():
        return ""
    blob = AUTH_PATH.read_bytes()
    if not blob.startswith(MAGIC) or len(blob) < 53:
        return ""
    nonce, mac, cipher = blob[5:21], blob[21:53], blob[53:]
    key = KEY_PATH.read_bytes()
    expect = hmac.new(key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expect):
        raise RuntimeError("auth.bin 校验失败")
    raw = bytes(a ^ b for a, b in zip(cipher, _keystream(key, nonce, len(cipher))))
    return raw.decode("utf-8")

def save_auth(code: str):
    code = (code or "").strip()
    if not code:
        raise ValueError("授权码为空")
    if os.name == "nt":
        AUTH_PATH.write_bytes(_windows_protect(code.encode("utf-8")))
        _chmod600(AUTH_PATH)
        return
    save_linux(code)
    data = _read_cfg()
    if "auth_code" in data:
        data.pop("auth_code", None)
        _write_cfg(data)

def load_auth() -> str:
    if os.name == "nt" and AUTH_PATH.exists():
        try:
            blob = AUTH_PATH.read_bytes()
            if blob.startswith(MAGIC):
                return load_linux()
            return _windows_unprotect(blob)
        except Exception:
            pass
    if os.name != "nt":
        try:
            code = load_linux()
            if code:
                return code
        except Exception:
            pass
    data = _read_cfg()
    plain = (data.get("auth_code") or "").strip()
    if plain and os.name != "nt":
        save_auth(plain)
        return plain
    return plain
