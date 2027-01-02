#!/usr/bin/env python3
from __future__ import annotations

import os
import secrets

from cryptography.fernet import Fernet

from auth_store import AuthStore, DATABASE_PATH
from config import ENV_PATH, read_env_file, write_env


def main() -> None:
    values = read_env_file()
    management_token = (
        os.environ.get("MANAGEMENT_TOKEN")
        or values.get("MANAGEMENT_TOKEN")
        or os.environ.get("API_TOKEN")
        or values.get("API_TOKEN")
    )
    generated_management_token = not bool(management_token)
    if not management_token:
        management_token = secrets.token_urlsafe(32)

    app_store_key = values.get("APP_STORE_KEY") or os.environ.get("APP_STORE_KEY")
    generated_store_key = not bool(app_store_key)
    if not app_store_key:
        if DATABASE_PATH.exists():
            raise SystemExit(
                "auth_store.sqlite3 已存在但没有 APP_STORE_KEY；请恢复原密钥，避免锁定已注册应用。"
            )
        app_store_key = Fernet.generate_key().decode("ascii")

    AuthStore(app_store_key)
    values.pop("API_TOKEN", None)
    values["MANAGEMENT_TOKEN"] = management_token
    values["APP_STORE_KEY"] = app_store_key
    write_env(values)

    print(f"管理认证与应用存储已初始化（配置文件：{ENV_PATH.name}）。")
    if generated_management_token:
        print("管理令牌（仅本次显示，请保存在受保护的位置）：")
        print(management_token)
    else:
        print("管理令牌已配置或从旧 API_TOKEN 迁移；为避免重复显示，未输出令牌值。")
    if generated_store_key:
        print("应用密钥加密密钥已生成并写入私有 .env；不要丢失或公开此文件。")
    print("应用密钥将加密保存在 auth_store.sqlite3；每个 app_key 只在注册响应中返回一次。")


if __name__ == "__main__":
    main()
