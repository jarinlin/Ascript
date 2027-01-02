#!/usr/bin/env python3
"""保存 QQ IMAP 授权码。Windows 用 DPAPI 加密 auth.bin；Linux 用本机密钥加密 auth.bin。"""
import getpass, os
from auth_store import save_auth

print("粘贴 QQ 邮箱 IMAP 授权码，然后按回车：", flush=True)
code = (getpass.getpass("授权码: ") if os.name != "nt" else input()).strip()
if not code:
    raise SystemExit("为空，未保存")
save_auth(code)
if os.name == "nt":
    print("已加密保存到 auth.bin，仅当前 Windows 用户可解密。")
else:
    print("已加密保存到 auth.bin，密钥在 auth.key。请把这两个文件权限保持为 600，不要单独拷走其中一个。")
