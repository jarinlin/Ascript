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
                CREATE TABLE IF NOT EXISTS speech_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    queue_id TEXT NOT NULL,
                    app_id TEXT NOT NULL,
                    app_name TEXT NOT NULL,
                    text TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_speech_logs_id ON speech_logs(id DESC);
                CREATE INDEX IF NOT EXISTS idx_speech_logs_app_id ON speech_logs(app_id, id DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_speech_logs_queue_id ON speech_logs(queue_id);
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

    def record_speech_enqueued(
        self,
        queue_id: str,
        app_id: str,
        app_name: str | None,
        text: str,
        created_at: str | None = None,
    ) -> None:
        created_at = created_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            if not app_name:
                row = connection.execute("SELECT name FROM apps WHERE app_id = ?", (app_id,)).fetchone()
                app_name = row["name"] if row is not None else app_id
            connection.execute(
                "INSERT INTO speech_logs(queue_id, app_id, app_name, text, status, created_at) "
                "VALUES(?, ?, ?, ?, 'queued', ?)",
                (queue_id, app_id, app_name, text, created_at),
            )
            connection.execute(
                "DELETE FROM speech_logs WHERE id <= ("
                "SELECT id FROM speech_logs ORDER BY id DESC LIMIT 1 OFFSET 1000)"
            )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def update_speech_log(
        self,
        queue_id: str,
        status: str,
        error: str | None = None,
        finished_at: str | None = None,
    ) -> None:
        if status not in {"spoken", "skipped", "failed"}:
            raise ValueError("invalid final speech log status")
        finished_at = finished_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
        short_error = str(error)[:200] if error else None
        connection = self._connect()
        try:
            connection.execute(
                "UPDATE speech_logs SET status = ?, error = ?, finished_at = ? WHERE queue_id = ?",
                (status, short_error, finished_at, queue_id),
            )
        finally:
            connection.close()

    def list_speech_logs(
        self,
        limit: int = 50,
        before_id: int | None = None,
        app_id: str | None = None,
        status: str | None = None,
    ) -> tuple[list[dict[str, Any]], int | None, bool]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("invalid_limit")
        clauses: list[str] = []
        values: list[Any] = []
        if before_id is not None:
            clauses.append("id < ?")
            values.append(before_id)
        if app_id is not None:
            clauses.append("app_id = ?")
            values.append(app_id)
        if status is not None:
            clauses.append("status = ?")
            values.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT id, queue_id, app_id, app_name, text, status, error, created_at, finished_at "
                "FROM speech_logs" + where + " ORDER BY id DESC LIMIT ?",
                (*values, limit + 1),
            ).fetchall()
        finally:
            connection.close()
        has_more = len(rows) > limit
        logs = [dict(row) for row in rows[:limit]]
        next_before_id = logs[-1]["id"] if has_more and logs else None
        return logs, next_before_id, has_more

    def close_interrupted_speech_logs(self) -> None:
        finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        connection = self._connect()
        try:
            connection.execute(
                "UPDATE speech_logs SET status = 'skipped', error = ?, finished_at = ? "
                "WHERE status = 'queued'",
                ("服务重启，播报任务已中断", finished_at),
            )
        finally:
            connection.close()
