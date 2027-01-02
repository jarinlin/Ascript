from __future__ import annotations

import hmac
import json
import logging
import os
import re
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qsl, urlsplit

from auth_store import AuthStore
from config import decrypt_password, load_config, load_env_file
from speaker import speak
from speech_queue import QueueFullError, QueueStoppingError, SpeechQueue

MAX_BODY_BYTES = 16 * 1024
MAX_TEXT_CHARS = 1000
MAX_ACTIVE_CONNECTIONS = 16
REQUEST_IDLE_TIMEOUT_SECONDS = 5
RATE_LIMIT_MAX_REQUESTS = 10
RATE_LIMIT_WINDOW_SECONDS = 60.0
TIMESTAMP_SKEW_SECONDS = 300
NONCE_TTL_EXTRA_SECONDS = 1
NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
TIMESTAMP_RE = re.compile(r"^(0|[1-9][0-9]{0,11})$")
APP_ID_RE = re.compile(r"^app_[A-Za-z0-9_-]{8,64}$")
SIGNATURE_RE = re.compile(r"^[0-9a-f]{64}$")


class RequestBodyError(Exception):
    def __init__(self, status: int, error: str) -> None:
        self.status = status
        self.error = error
        super().__init__(error)


def signing_bytes(timestamp: str, nonce: str, raw_body: bytes) -> bytes:
    """Canonical bytes signed by each application for POST /speak."""
    return b"POST\n/speak\n" + timestamp.encode("ascii") + b"\n" + nonce.encode("ascii") + b"\n" + raw_body


def sign_speak_request(app_key: str, timestamp: str, nonce: str, raw_body: bytes) -> str:
    return hmac.new(app_key.encode("ascii"), signing_bytes(timestamp, nonce, raw_body), "sha256").hexdigest()


class SpeakHandler(BaseHTTPRequestHandler):
    server_version = "mispeaker/2.0"

    def setup(self) -> None:
        self.request.settimeout(REQUEST_IDLE_TIMEOUT_SECONDS)
        super().setup()

    def log_message(self, _format: str, *args: object) -> None:
        # Never log request bodies, credentials, signatures, or client-supplied headers.
        return

    def _reply(
        self,
        status: int,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> None:
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def _safe(self, handler: Callable[[], None]) -> None:
        try:
            handler()
        except RequestBodyError as exc:
            self._reply(exc.status, {"ok": False, "error": exc.error})
        except Exception as exc:
            # Exception type only: no request body, authentication material, or cloud response.
            print(f"HTTP request failed ({type(exc).__name__})", flush=True)
            self._reply(500, {"ok": False, "error": "internal_error"})

    def _single_header(self, name: str) -> str | None:
        getter = getattr(self.headers, "get_all", None)
        if getter is not None:
            values = getter(name, [])
        else:
            value = self.headers.get(name)
            values = [] if value is None else [value]
        if len(values) != 1:
            return None
        return values[0].strip()

    def _read_body(self) -> bytes:
        length_text = self._single_header("Content-Length")
        if length_text is None or not length_text.isdigit():
            raise RequestBodyError(400, "invalid_content_length")
        length = int(length_text)
        if length <= 0:
            raise RequestBodyError(400, "empty_body")
        if length > MAX_BODY_BYTES:
            raise RequestBodyError(413, "body_too_large")
        try:
            raw_body = self.rfile.read(length)
        except TimeoutError as exc:
            raise RequestBodyError(408, "request_timeout") from exc
        if len(raw_body) != length:
            raise RequestBodyError(400, "incomplete_body")
        return raw_body

    @staticmethod
    def _json_object(raw_body: bytes) -> dict[str, Any]:
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RequestBodyError(400, "invalid_json") from exc
        if not isinstance(body, dict):
            raise RequestBodyError(400, "json_object_required")
        return body

    def _require_management(self) -> bool:
        expected = self.server.management_token  # type: ignore[attr-defined]
        supplied = self._single_header("Authorization")
        if supplied is None or not hmac.compare_digest(supplied, f"Bearer {expected}"):
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return False
        return True

    def _do_get(self) -> None:
        route = urlsplit(self.path).path
        if route not in {"/admin/apps", "/admin/settings", "/admin/logs"}:
            self._reply(404, {"ok": False, "error": "not_found"})
            return
        if not self._require_management():
            return
        store: AuthStore = self.server.store  # type: ignore[attr-defined]
        if route == "/admin/logs":
            self._handle_logs(store)
            return
        if route == "/admin/apps":
            self._reply(200, {"ok": True, "apps": store.list_apps()})
            return
        speech_queue: SpeechQueue = self.server.speech_queue  # type: ignore[attr-defined]
        self._reply(
            200,
            {
                "ok": True,
                "speech_enabled": store.get_speech_enabled(),
                "queue_size": speech_queue.queue_size,
                "speaking": speech_queue.speaking,
            },
        )

    def _handle_logs(self, store: AuthStore) -> None:
        query = urlsplit(self.path).query
        params: dict[str, str] = {}
        for name, value in parse_qsl(query, keep_blank_values=True):
            if name not in {"limit", "before_id", "app_id", "status"}:
                self._reply(400, {"ok": False, "error": "invalid_query"})
                return
            if name in params:
                self._reply(400, {"ok": False, "error": "duplicate_parameter"})
                return
            params[name] = value

        limit = 50
        if "limit" in params:
            value = params["limit"]
            if re.fullmatch(r"[0-9]{1,3}", value) is None or not 1 <= int(value) <= 200:
                self._reply(400, {"ok": False, "error": "invalid_limit"})
                return
            limit = int(value)
        before_id = None
        if "before_id" in params:
            value = params["before_id"]
            if re.fullmatch(r"[1-9][0-9]{0,18}", value) is None or int(value) > 9223372036854775807:
                self._reply(400, {"ok": False, "error": "invalid_before_id"})
                return
            before_id = int(value)
        app_id = params.get("app_id")
        if app_id is not None and APP_ID_RE.fullmatch(app_id) is None:
            self._reply(400, {"ok": False, "error": "invalid_app_id"})
            return
        status = params.get("status")
        if status is not None and status not in {"queued", "spoken", "skipped", "failed"}:
            self._reply(400, {"ok": False, "error": "invalid_status"})
            return
        logs, next_before_id, has_more = store.list_speech_logs(
            limit=limit, before_id=before_id, app_id=app_id, status=status
        )
        self._reply(
            200,
            {"ok": True, "logs": logs, "next_before_id": next_before_id, "has_more": has_more},
        )

    def do_GET(self) -> None:
        self._safe(self._do_get)

    def _do_post(self) -> None:
        route = urlsplit(self.path).path
        if route == "/speak":
            self._handle_speak()
            return
        if route != "/admin/apps":
            self._reply(404, {"ok": False, "error": "not_found"})
            return
        if not self._require_management():
            return
        body = self._json_object(self._read_body())
        name = body.get("name")
        if not isinstance(name, str):
            self._reply(400, {"ok": False, "error": "name_must_be_a_string"})
            return
        try:
            app, app_key = self.server.store.register_app(name)  # type: ignore[attr-defined]
        except ValueError:
            self._reply(400, {"ok": False, "error": "name_must_be_1_to_80_characters"})
            return
        # app_key is returned only in this creation response and never persisted in plaintext.
        self._reply(201, {"ok": True, "app": {**app, "app_key": app_key}})

    def do_POST(self) -> None:
        self._safe(self._do_post)

    def _do_patch(self) -> None:
        route = urlsplit(self.path).path
        match = re.fullmatch(r"/admin/apps/([A-Za-z0-9_-]+)", route)
        if match is None:
            self._reply(404, {"ok": False, "error": "not_found"})
            return
        if not self._require_management():
            return
        body = self._json_object(self._read_body())
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            self._reply(400, {"ok": False, "error": "enabled_must_be_boolean"})
            return
        app_id = match.group(1)
        store: AuthStore = self.server.store  # type: ignore[attr-defined]
        if not store.set_app_enabled(app_id, enabled):
            self._reply(404, {"ok": False, "error": "app_not_found"})
            return
        self._reply(200, {"ok": True, "app_id": app_id, "enabled": enabled})

    def do_PATCH(self) -> None:
        self._safe(self._do_patch)

    def _do_put(self) -> None:
        if urlsplit(self.path).path != "/admin/settings":
            self._reply(404, {"ok": False, "error": "not_found"})
            return
        if not self._require_management():
            return
        body = self._json_object(self._read_body())
        enabled = body.get("speech_enabled")
        if not isinstance(enabled, bool):
            self._reply(400, {"ok": False, "error": "speech_enabled_must_be_boolean"})
            return
        store: AuthStore = self.server.store  # type: ignore[attr-defined]
        store.set_speech_enabled(enabled)
        self._reply(200, {"ok": True, "speech_enabled": enabled})

    def do_PUT(self) -> None:
        self._safe(self._do_put)

    def _handle_speak(self) -> None:
        raw_body = self._read_body()
        app_id = self._single_header("X-App-Id")
        timestamp_text = self._single_header("X-Timestamp")
        nonce = self._single_header("X-Nonce")
        supplied_signature = self._single_header("X-Signature")
        if (
            app_id is None
            or not APP_ID_RE.fullmatch(app_id)
            or timestamp_text is None
            or not TIMESTAMP_RE.fullmatch(timestamp_text)
            or nonce is None
            or not NONCE_RE.fullmatch(nonce)
            or supplied_signature is None
            or not SIGNATURE_RE.fullmatch(supplied_signature)
        ):
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return

        timestamp = int(timestamp_text)
        now = time.time()
        if abs(now - timestamp) > TIMESTAMP_SKEW_SECONDS:
            self._reply(401, {"ok": False, "error": "invalid_timestamp"})
            return

        store: AuthStore = self.server.store  # type: ignore[attr-defined]
        app = store.get_app_credentials(app_id)
        if app is None:
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return
        expected_signature = sign_speak_request(app["app_key"], timestamp_text, nonce, raw_body)
        if not hmac.compare_digest(supplied_signature, expected_signature):
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return

        nonce_expiry = timestamp + TIMESTAMP_SKEW_SECONDS + NONCE_TTL_EXTRA_SECONDS
        if not store.consume_nonce(app_id, nonce, nonce_expiry, now=now):
            self._reply(409, {"ok": False, "error": "replay_detected"})
            return

        body = self._json_object(raw_body)
        text = body.get("text")
        if not isinstance(text, str):
            self._reply(400, {"ok": False, "error": "text_must_be_a_string"})
            return
        text = text.strip()
        if not text:
            self._reply(400, {"ok": False, "error": "text_is_required"})
            return
        if len(text) > MAX_TEXT_CHARS:
            self._reply(413, {"ok": False, "error": "text_too_long"})
            return

        policy = store.speech_policy(app_id)
        if policy is None:
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return
        global_enabled, app_enabled = policy
        if not global_enabled:
            self._reply(403, {"ok": False, "error": "speech_disabled"})
            return
        if not app_enabled:
            self._reply(403, {"ok": False, "error": "app_disabled"})
            return

        retry_after = store.allow_rate(
            app_id,
            RATE_LIMIT_MAX_REQUESTS,
            RATE_LIMIT_WINDOW_SECONDS,
        )
        if retry_after is not None:
            self._reply(
                429,
                {"ok": False, "error": "rate_limited"},
                {"Retry-After": str(retry_after)},
            )
            return
        try:
            speech_queue: SpeechQueue = self.server.speech_queue  # type: ignore[attr-defined]
            def record_enqueued(queue_id: str) -> None:
                try:
                    store.record_speech_enqueued(
                        queue_id=queue_id,
                        app_id=app_id,
                        app_name=app["name"],
                        text=text,
                    )
                except Exception as exc:
                    print(f"Speech history write failed ({type(exc).__name__})", flush=True)

            receipt = speech_queue.enqueue(app_id, text, on_enqueued=record_enqueued)
        except QueueFullError:
            self._reply(503, {"ok": False, "error": "queue_full"})
            return
        except QueueStoppingError:
            self._reply(503, {"ok": False, "error": "queue_stopping"})
            return
        self._reply(
            202,
            {
                "ok": True,
                "queued": True,
                "queue_id": receipt.queue_id,
                "queue_position": receipt.queue_position,
                "queue_size": receipt.queue_size,
            },
        )

    def _do_delete(self) -> None:
        self._reply(405, {"ok": False, "error": "method_not_allowed"}, {"Allow": "GET, POST, PUT, PATCH"})

    def do_DELETE(self) -> None:
        self._safe(self._do_delete)


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Threaded server with a hard cap on active client connections."""

    daemon_threads = True
    request_queue_size = MAX_ACTIVE_CONNECTIONS

    def __init__(self, server_address: tuple[str, int], handler_class: type[BaseHTTPRequestHandler]) -> None:
        self._worker_slots = threading.BoundedSemaphore(MAX_ACTIVE_CONNECTIONS)
        super().__init__(server_address, handler_class)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._worker_slots.acquire(blocking=False):
            body = b'{"ok":false,"error":"server_busy"}'
            response = (
                b"HTTP/1.0 503 Service Unavailable\r\n"
                b"Content-Type: application/json; charset=utf-8\r\n"
                b"Cache-Control: no-store\r\n"
                b"Connection: close\r\n"
                b"Content-Length: "
                + str(len(body)).encode("ascii")
                + b"\r\n\r\n"
                + body
            )
            try:
                request.sendall(response)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


def main() -> None:
    load_env_file()
    logging.getLogger("miservice").setLevel(logging.CRITICAL)
    config = load_config()
    management_token = os.environ.get("MANAGEMENT_TOKEN", "")
    app_store_key = os.environ.get("APP_STORE_KEY", "")
    if not management_token or not app_store_key:
        raise SystemExit("Management credentials are missing. Run: python setup_admin.py")
    if not config.get("user_id") or not config.get("password_enc"):
        raise SystemExit("Xiaomi configuration is missing. Run: python setup_auth.py")
    decrypt_password(config)
    try:
        store = AuthStore(app_store_key)
    except ValueError as exc:
        raise SystemExit("APP_STORE_KEY is invalid. Run: python setup_admin.py") from exc

    host = str(config.get("host", "0.0.0.0"))
    try:
        port = int(config.get("port", 8898))
    except (TypeError, ValueError) as exc:
        raise SystemExit("config.json has an invalid port") from exc
    if not 1 <= port <= 65535:
        raise SystemExit("config.json port must be between 1 and 65535")

    server = BoundedThreadingHTTPServer((host, port), SpeakHandler)
    try:
        store.close_interrupted_speech_logs()
    except Exception as exc:
        print(f"Speech history recovery failed ({type(exc).__name__})", flush=True)
    speech_queue = SpeechQueue(store, config, speak)
    server.management_token = management_token  # type: ignore[attr-defined]
    server.store = store  # type: ignore[attr-defined]
    server.config = config  # type: ignore[attr-defined]
    server.speech_queue = speech_queue  # type: ignore[attr-defined]
    print(
        f"mispeaker listening on {host}:{port} "
        f"(max_connections={MAX_ACTIVE_CONNECTIONS}, idle_timeout={REQUEST_IDLE_TIMEOUT_SECONDS}s, "
        f"max_queue_size={speech_queue.max_queue_size})",
        flush=True,
    )
    shutdown_requested = threading.Event()

    def request_shutdown(_signum: int, _frame: Any) -> None:
        if shutdown_requested.is_set():
            return
        shutdown_requested.set()
        threading.Thread(
            target=server.shutdown,
            name="mispeaker-http-shutdown",
            daemon=True,
        ).start()

    previous_handlers: dict[int, Any] = {}
    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                previous_handlers[signum] = signal.signal(signum, request_shutdown)
            except (OSError, ValueError):
                continue
        server.serve_forever()
    finally:
        server.server_close()
        speech_queue.shutdown()
        for signum, previous_handler in previous_handlers.items():
            try:
                signal.signal(signum, previous_handler)
            except (OSError, ValueError):
                pass
