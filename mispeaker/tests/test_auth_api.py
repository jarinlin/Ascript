from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet

import http_api
from auth_store import AuthStore
from speech_queue import SpeechQueue


class FakeHandler(http_api.SpeakHandler):
    def __init__(
        self,
        store: AuthStore,
        method: str,
        path: str,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
        speech_queue: SpeechQueue | None = None,
    ) -> None:
        self.server = SimpleNamespace(
            store=store,
            management_token="test-management-token",
            config={"test": True},
            speech_queue=speech_queue,
        )
        self.path = path
        self.headers = Message()
        for name, value in (headers or {}).items():
            self.headers[name] = value
        self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.response_headers: dict[str, str] = {}
        self.status = 0
        self.method = method

    def send_response(self, status: int, message: str | None = None) -> None:
        self.status = status

    def send_header(self, name: str, value: str) -> None:
        self.response_headers[name] = value

    def end_headers(self) -> None:
        return


class AuthApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store_key = Fernet.generate_key().decode("ascii")
        self.store = AuthStore(self.store_key, Path(self.temp_dir.name) / "auth.sqlite3")
        self.app, self.app_key = self.store.register_app("test caller")
        self.speak_calls: list[tuple[str, dict[str, object]]] = []
        self.speech_queue = SpeechQueue(
            self.store,
            {"test": True, "speech_gap_min_seconds": 0, "speech_gap_max_seconds": 0},
            self.fake_speak,
            sleep_fn=lambda _seconds: None,
        )
        self.addCleanup(self.speech_queue.shutdown)

    @staticmethod
    def json_bytes(value: dict[str, object]) -> bytes:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def request_speak(
        self,
        raw_body: bytes | None = None,
        *,
        nonce: str = "abcdefghijklmnop",
        timestamp: str | None = None,
        signature: str | None = None,
        speech_queue: SpeechQueue | None = None,
    ) -> FakeHandler:
        if raw_body is None:
            raw_body = self.json_bytes({"text": "hello"})
        if timestamp is None:
            timestamp = str(int(http_api.time.time()))
        if signature is None:
            signature = http_api.sign_speak_request(self.app_key, timestamp, nonce, raw_body)
        handler = FakeHandler(
            self.store,
            "POST",
            "/speak",
            raw_body,
            {
                "X-App-Id": self.app["app_id"],
                "X-Timestamp": timestamp,
                "X-Nonce": nonce,
                "X-Signature": signature,
            },
            speech_queue=speech_queue if speech_queue is not None else self.speech_queue,
        )
        return handler

    def fake_speak(self, text: str, config: dict[str, object]) -> None:
        self.speak_calls.append((text, config))

    def test_management_registers_app_and_only_list_returns_no_key(self) -> None:
        raw_body = self.json_bytes({"name": "telegram-alerts"})
        handler = FakeHandler(
            self.store,
            "POST",
            "/admin/apps",
            raw_body,
            {"Authorization": "Bearer test-management-token"},
        )
        handler.do_POST()
        payload = json.loads(handler.wfile.getvalue())
        self.assertEqual(handler.status, 201)
        self.assertIn("app_key", payload["app"])
        self.assertTrue(payload["app"]["app_key"])

        listed = FakeHandler(
            self.store,
            "GET",
            "/admin/apps",
            headers={"Authorization": "Bearer test-management-token"},
        )
        listed.do_GET()
        self.assertEqual(listed.status, 200)
        listing_text = listed.wfile.getvalue().decode("utf-8")
        self.assertNotIn("app_key", listing_text)
        self.assertNotIn(payload["app"]["app_key"], listing_text)

    def test_management_requires_bearer_token(self) -> None:
        handler = FakeHandler(self.store, "GET", "/admin/apps")
        handler.do_GET()
        self.assertEqual(handler.status, 401)
        self.assertEqual(json.loads(handler.wfile.getvalue())["error"], "unauthorized")

    def test_valid_hmac_speaks_and_exact_replay_is_rejected(self) -> None:
        handler = self.request_speak()
        handler.do_POST()
        replay = self.request_speak()
        replay.do_POST()
        self.assertTrue(self.speech_queue.wait_until_idle(timeout=1))
        payload = json.loads(handler.wfile.getvalue())
        self.assertEqual(handler.status, 202)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["queued"])
        self.assertEqual(payload["queue_position"], 1)
        self.assertEqual(payload["queue_size"], 1)
        self.assertTrue(payload["queue_id"].startswith("q_"))
        self.assertEqual(replay.status, 409)
        self.assertEqual(json.loads(replay.wfile.getvalue())["error"], "replay_detected")
        self.assertEqual(self.speak_calls, [("hello", self.speech_queue.config)])

    def test_queue_full_returns_503(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def held_speak(_text: str, _config: dict[str, object]) -> None:
            started.set()
            release.wait(2)

        queue = SpeechQueue(
            self.store,
            {"max_queue_size": 1, "speech_gap_min_seconds": 0, "speech_gap_max_seconds": 0},
            held_speak,
            sleep_fn=lambda _seconds: None,
        )
        self.addCleanup(queue.shutdown)
        self.addCleanup(release.set)

        first = self.request_speak(nonce="queuefillnonce001", speech_queue=queue)
        first.do_POST()
        self.assertTrue(started.wait(1))
        second = self.request_speak(nonce="queuefillnonce002", speech_queue=queue)
        second.do_POST()
        third = self.request_speak(nonce="queuefillnonce003", speech_queue=queue)
        third.do_POST()

        self.assertEqual(first.status, 202)
        self.assertEqual(second.status, 202)
        self.assertEqual(json.loads(second.wfile.getvalue())["queue_position"], 2)
        self.assertEqual(third.status, 503)
        self.assertEqual(json.loads(third.wfile.getvalue())["error"], "queue_full")
        release.set()
        self.assertTrue(queue.wait_until_idle(timeout=1))

    def test_body_change_invalidates_signature(self) -> None:
        body = self.json_bytes({"text": "hello"})
        timestamp = str(int(http_api.time.time()))
        nonce = "qrstuvwxyzABCDEF"
        signature = http_api.sign_speak_request(self.app_key, timestamp, nonce, body)
        handler = self.request_speak(
            self.json_bytes({"text": "changed"}), nonce=nonce, timestamp=timestamp, signature=signature
        )
        handler.do_POST()
        self.assertEqual(handler.status, 401)
        self.assertEqual(self.speak_calls, [])

    def test_timestamp_outside_window_is_rejected(self) -> None:
        timestamp = str(int(http_api.time.time()) - http_api.TIMESTAMP_SKEW_SECONDS - 5)
        body = self.json_bytes({"text": "hello"})
        nonce = "oldtimestampnonce"
        signature = http_api.sign_speak_request(self.app_key, timestamp, nonce, body)
        handler = self.request_speak(body, nonce=nonce, timestamp=timestamp, signature=signature)
        handler.do_POST()
        self.assertEqual(handler.status, 401)
        self.assertEqual(json.loads(handler.wfile.getvalue())["error"], "invalid_timestamp")

    def test_app_and_global_switches_block_speech(self) -> None:
        self.store.set_app_enabled(self.app["app_id"], False)
        disabled_app = self.request_speak(nonce="disabledappnonce1")
        disabled_app.do_POST()
        self.assertEqual(disabled_app.status, 403)
        self.assertEqual(json.loads(disabled_app.wfile.getvalue())["error"], "app_disabled")

        self.store.set_app_enabled(self.app["app_id"], True)
        self.store.set_speech_enabled(False)
        disabled_global = self.request_speak(nonce="disabledglobal001")
        disabled_global.do_POST()
        self.assertEqual(disabled_global.status, 403)
        self.assertEqual(json.loads(disabled_global.wfile.getvalue())["error"], "speech_disabled")
        self.assertEqual(self.speak_calls, [])

    def test_management_can_update_global_and_app_switches(self) -> None:
        global_handler = FakeHandler(
            self.store,
            "PUT",
            "/admin/settings",
            self.json_bytes({"speech_enabled": False}),
            {"Authorization": "Bearer test-management-token"},
        )
        global_handler.do_PUT()
        self.assertEqual(global_handler.status, 200)
        self.assertFalse(self.store.get_speech_enabled())

        app_handler = FakeHandler(
            self.store,
            "PATCH",
            f"/admin/apps/{self.app['app_id']}",
            self.json_bytes({"enabled": False}),
            {"Authorization": "Bearer test-management-token"},
        )
        app_handler.do_PATCH()
        self.assertEqual(app_handler.status, 200)
        self.assertFalse(self.store.list_apps()[0]["enabled"])

    def test_management_settings_reports_queue_state(self) -> None:
        handler = FakeHandler(
            self.store,
            "GET",
            "/admin/settings",
            headers={"Authorization": "Bearer test-management-token"},
            speech_queue=self.speech_queue,
        )
        handler.do_GET()
        payload = json.loads(handler.wfile.getvalue())
        self.assertEqual(handler.status, 200)
        self.assertEqual(payload["queue_size"], 0)
        self.assertFalse(payload["speaking"])

    def test_nonce_persists_across_store_reopen(self) -> None:
        now = 1000.0
        self.assertTrue(self.store.consume_nonce(self.app["app_id"], "persistednonce001", 1601.0, now=now))
        reopened = AuthStore(self.store_key, self.store.path)
        self.assertFalse(reopened.consume_nonce(self.app["app_id"], "persistednonce001", 1601.0, now=now + 1))

    def test_store_rejects_mismatched_encryption_key(self) -> None:
        wrong_key = Fernet.generate_key().decode("ascii")
        with self.assertRaisesRegex(ValueError, "does not match the existing application store"):
            AuthStore(wrong_key, self.store.path)

    def test_rate_limit_is_per_application(self) -> None:
        for second in range(http_api.RATE_LIMIT_MAX_REQUESTS):
            self.assertIsNone(self.store.allow_rate(self.app["app_id"], 10, 60, now=1000 + second))
        retry_after = self.store.allow_rate(self.app["app_id"], 10, 60, now=1010)
        self.assertIsNotNone(retry_after)
        other, _ = self.store.register_app("other caller")
        self.assertIsNone(self.store.allow_rate(other["app_id"], 10, 60, now=1010))

    def test_database_does_not_contain_plain_app_key(self) -> None:
        raw = self.store.path.read_bytes()
        wal = Path(str(self.store.path) + "-wal")
        wal_raw = wal.read_bytes() if wal.exists() else b""
        self.assertNotIn(self.app_key.encode("ascii"), raw + wal_raw)


if __name__ == "__main__":
    unittest.main()
