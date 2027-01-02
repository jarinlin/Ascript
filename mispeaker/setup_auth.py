#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import getpass
import logging
import os
import secrets
from typing import Any

import aiohttp
from cryptography.fernet import Fernet
from miservice import MiAccount, MiNAService

from auth_store import AuthStore, DATABASE_PATH
from config import TOKEN_CACHE_PATH, load_config, load_env_file, read_env_file, write_config, write_env
from devices import device_name, pro_devices

logging.getLogger("miservice").setLevel(logging.CRITICAL)


async def get_devices(user_id: str, password: str) -> list[dict[str, Any]]:
    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        account = MiAccount(session, user_id, password, str(TOKEN_CACHE_PATH))
        return await MiNAService(account).device_list() or []


def choose_device(devices: list[dict[str, Any]]) -> dict[str, Any]:
    candidates = pro_devices(devices)
    if not candidates:
        names = ", ".join(device_name(item) for item in devices) or "无"
        raise RuntimeError(f"没有找到名称含 Pro 的设备。当前设备：{names}")
    if len(candidates) == 1:
        return candidates[0]
    print("找到多个名称含 Pro 的设备：")
    for index, item in enumerate(candidates, start=1):
        print(f"  {index}. {device_name(item)}")
    while True:
        answer = input(f"请选择设备编号 (1-{len(candidates)}): ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(candidates):
            return candidates[int(answer) - 1]
        print("请输入列表中的编号。")


def main() -> None:
    load_env_file()
    env_values = read_env_file()
    user_id = input("小米 ID（数字账号）: ").strip()
    if not user_id.isdigit():
        raise SystemExit("小米 ID 必须是数字账号。")
    password = getpass.getpass("小米密码（输入时不回显）: ")
    if not password:
        raise SystemExit("密码不能为空。")

    key_text = os.environ.get("MI_KEY") or env_values.get("MI_KEY") or Fernet.generate_key().decode("ascii")
    try:
        fernet = Fernet(key_text.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise SystemExit(".env 中 MI_KEY 格式无效；请移走 .env 后重新运行。") from exc

    management_token = (
        os.environ.get("MANAGEMENT_TOKEN")
        or env_values.get("MANAGEMENT_TOKEN")
        or os.environ.get("API_TOKEN")
        or env_values.get("API_TOKEN")
    )
    generated_management_token = not bool(management_token)
    if not management_token:
        management_token = secrets.token_urlsafe(32)
    app_store_key = env_values.get("APP_STORE_KEY") or os.environ.get("APP_STORE_KEY")
    if not app_store_key:
        if DATABASE_PATH.exists():
            raise SystemExit(
                "auth_store.sqlite3 已存在但没有 APP_STORE_KEY；请恢复原密钥，避免锁定已注册应用。"
            )
        app_store_key = Fernet.generate_key().decode("ascii")
    try:
        AuthStore(app_store_key)
    except ValueError as exc:
        raise SystemExit(f"应用密钥存储校验失败：{exc}") from None
    config = load_config()
    config["user_id"] = user_id
    config["password_enc"] = fernet.encrypt(password.encode("utf-8")).decode("ascii")
    config.setdefault("host", "0.0.0.0")
    config.setdefault("port", 8898)
    env_values.pop("API_TOKEN", None)
    env_values.update(
        {
            "MI_KEY": key_text,
            "MANAGEMENT_TOKEN": management_token,
            "APP_STORE_KEY": app_store_key,
        }
    )
    write_env(env_values)
    write_config(config)
    if generated_management_token:
        print("管理令牌（仅本次显示，请保存在受保护的位置）：")
        print(management_token)

    try:
        devices = asyncio.run(get_devices(user_id, password))
    except Exception as exc:
        raise SystemExit(
            f"小米云登录/设备读取失败（{type(exc).__name__}）。请检查网络、账号和密码后重新运行。"
        ) from None
    finally:
        password = ""

    try:
        selected = choose_device(devices)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    config["device_name"] = device_name(selected)
    write_config(config)
    print(f"设置完成，已连接并选定设备：{device_name(selected)}")
    print("小米密码保存在 config.json；管理令牌和应用密钥加密密钥保存在私有 .env。")


if __name__ == "__main__":
    main()
