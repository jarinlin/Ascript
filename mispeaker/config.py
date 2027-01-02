from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

PROJECT_ROOT = Path(__file__).resolve().parent
ENV_PATH = PROJECT_ROOT / ".env"
CONFIG_PATH = PROJECT_ROOT / "config.json"
TOKEN_CACHE_PATH = PROJECT_ROOT / ".mi.token"


def load_env_file(path: Path = ENV_PATH) -> None:
    """Load simple KEY=VALUE entries without overriding the process environment."""
    for name, value in read_env_file(path).items():
        os.environ.setdefault(name, value)


def read_env_file(path: Path = ENV_PATH) -> dict[str, str]:
    """Read simple KEY=VALUE entries without modifying the process environment."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name:
            values[name] = value
    return values


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("config.json must contain a JSON object")
    return value


def write_private(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def write_env(values: dict[str, str]) -> None:
    lines = ["# Keep this file private; it contains authentication credentials and encryption keys."]
    for name in ("MI_KEY", "MANAGEMENT_TOKEN", "APP_STORE_KEY", "API_TOKEN"):
        if values.get(name):
            lines.append(f"{name}={values[name]}")
    for name, value in sorted(values.items()):
        if name not in {"MI_KEY", "MANAGEMENT_TOKEN", "APP_STORE_KEY", "API_TOKEN"} and value:
            lines.append(f"{name}={value}")
    write_private(ENV_PATH, "\n".join(lines) + "\n")


def write_config(config: dict[str, Any]) -> None:
    write_private(CONFIG_PATH, json.dumps(config, ensure_ascii=False, indent=2) + "\n")


def decrypt_password(config: dict[str, Any]) -> str:
    key = os.environ.get("MI_KEY")
    encrypted = config.get("password_enc")
    if not key or not encrypted:
        raise RuntimeError("Encrypted Xiaomi password or MI_KEY is missing; run setup_auth.py")
    try:
        return Fernet(key.encode("ascii")).decrypt(encrypted.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError) as exc:
        raise RuntimeError("Could not decrypt the saved Xiaomi password; rerun setup_auth.py") from exc
