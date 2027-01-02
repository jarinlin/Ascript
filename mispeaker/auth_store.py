from __future__ import annotations

import math
import os
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from config import PROJECT_ROOT

DATABASE_PATH = PROJECT_ROOT / "auth_store.sqlite3"


class AuthStore:
    """Persistent application credentials, speech policy, and replay protection."""

    def __init__(self, encryption_key: str, path: Path = DATABASE_PATH) -> None:
        if not encryption_key:
            raise ValueError("APP_STORE_KEY is required")
        try:
            self._fernet = Fernet(encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValueError("APP_STORE_KEY is invalid") from exc
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()
        self._validate_existing_keys()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS apps (
                    app_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    key_enc TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS nonces (
                    app_id TEXT NOT NULL,
                    nonce TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    PRIMARY KEY (app_id, nonce)
                );
                CREATE INDEX IF NOT EXISTS idx_nonces_expiry ON nonces(expires_at);
                CREATE TABLE IF NOT EXISTS rate_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app_id TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rate_events_app_time
                    ON rate_events(app_id, created_at);
                CREATE TABLE IF NOT EXISTS speech_lock (
                    lock_id INTEGER PRIMARY KEY CHECK (lock_id = 1),
                    owner TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES('speech_enabled', 'true')"
            )
        finally:
            connection.close()
        self._chmod_state_files()

    def _chmod_state_files(self) -> None:
        for candidate in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")):
            try:
                if candidate.exists():
                    candidate.chmod(0o600)
            except OSError:
                pass

    def _validate_existing_keys(self) -> None:
        connection = self._connect()
        try:
            rows = connection.execute("SELECT key_enc FROM apps").fetchall()
        finally:
            connection.close()
        try:
            for row in rows:
                self._fernet.decrypt(row["key_enc"].encode("ascii"))
        except (InvalidToken, UnicodeDecodeError, ValueError) as exc:
            raise ValueError("APP_STORE_KEY does not match the existing application store") from exc

    def register_app(self, name: str) -> tuple[dict[str, Any], str]:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 80:
            raise ValueError("name_must_be_1_to_80_characters")
        app_id = "app_" + secrets.token_urlsafe(12)
        app_key = secrets.token_urlsafe(32)
        key_enc = self._fernet.encrypt(app_key.encode("ascii")).decode("ascii")
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO apps(app_id, name, key_enc, enabled, created_at) VALUES(?, ?, ?, 1, ?)",
                (app_id, clean_name, key_enc, created_at),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        self._chmod_state_files()
        return {
            "app_id": app_id,
            "name": clean_name,
            "enabled": True,
            "created_at": created_at,
        }, app_key

    def list_apps(self) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT app_id, name, enabled, created_at FROM apps ORDER BY created_at, app_id"
            ).fetchall()
            return [
                {
                    "app_id": row["app_id"],
                    "name": row["name"],
                    "enabled": bool(row["enabled"]),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
        finally:
            connection.close()

    def get_app_credentials(self, app_id: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT app_id, name, key_enc, enabled, created_at FROM apps WHERE app_id = ?",
                (app_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        try:
            app_key = self._fernet.decrypt(row["key_enc"].encode("ascii")).decode("ascii")
        except (InvalidToken, UnicodeDecodeError, ValueError) as exc:
            raise RuntimeError("Stored application key could not be decrypted") from exc
        return {
            "app_id": row["app_id"],
            "name": row["name"],
            "app_key": app_key,
            "enabled": bool(row["enabled"]),
            "created_at": row["created_at"],
        }

    def set_app_enabled(self, app_id: str, enabled: bool) -> bool:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE apps SET enabled = ? WHERE app_id = ?",
                (1 if enabled else 0, app_id),
            )
            connection.commit()
            return cursor.rowcount == 1
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def speech_policy(self, app_id: str) -> tuple[bool, bool] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT a.enabled AS app_enabled, s.value AS global_enabled "
                "FROM apps AS a CROSS JOIN settings AS s "
                "WHERE a.app_id = ? AND s.key = 'speech_enabled'",
                (app_id,),
            ).fetchone()
            if row is None:
                return None
            return row["global_enabled"] == "true", bool(row["app_enabled"])
        finally:
            connection.close()

    def get_speech_enabled(self) -> bool:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = 'speech_enabled'"
            ).fetchone()
            return row is not None and row["value"] == "true"
        finally:
            connection.close()

    def set_speech_enabled(self, enabled: bool) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO settings(key, value) VALUES('speech_enabled', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("true" if enabled else "false",),
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def consume_nonce(self, app_id: str, nonce: str, expires_at: float, now: float | None = None) -> bool:
        current = time.time() if now is None else now
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM nonces WHERE expires_at <= ?", (current,))
            try:
                connection.execute(
                    "INSERT INTO nonces(app_id, nonce, expires_at) VALUES(?, ?, ?)",
                    (app_id, nonce, expires_at),
                )
            except sqlite3.IntegrityError:
                connection.commit()
                return False
            connection.commit()
            return True
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
            self._chmod_state_files()

    def allow_rate(
        self,
        app_id: str,
        max_requests: int,
        window_seconds: float,
        now: float | None = None,
    ) -> int | None:
        current = time.time() if now is None else now
        cutoff = current - window_seconds
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM rate_events WHERE app_id = ? AND created_at <= ?",
                (app_id, cutoff),
            )
            rows = connection.execute(
                "SELECT created_at FROM rate_events WHERE app_id = ? ORDER BY created_at",
                (app_id,),
            ).fetchall()
            if len(rows) >= max_requests:
                retry_after = max(1, math.ceil(rows[0]["created_at"] + window_seconds - current))
                connection.commit()
                return retry_after
            connection.execute(
                "INSERT INTO rate_events(app_id, created_at) VALUES(?, ?)",
                (app_id, current),
            )
            connection.commit()
            return None
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def try_acquire_speech(self, owner: str, now: float, lease_seconds: float = 90.0) -> bool:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT owner, expires_at FROM speech_lock WHERE lock_id = 1"
            ).fetchone()
            if row is not None and row["expires_at"] > now and row["owner"] != owner:
                connection.commit()
                return False
            connection.execute(
                "INSERT INTO speech_lock(lock_id, owner, expires_at) VALUES(1, ?, ?) "
                "ON CONFLICT(lock_id) DO UPDATE SET owner = excluded.owner, expires_at = excluded.expires_at",
                (owner, now + lease_seconds),
            )
            connection.commit()
            return True
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def release_speech(self, owner: str) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM speech_lock WHERE lock_id = 1 AND owner = ?", (owner,))
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
