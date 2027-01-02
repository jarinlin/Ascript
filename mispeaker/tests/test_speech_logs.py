from __future__ import annotations

import io
import json
import logging
import secrets
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from cryptography.fernet import Fernet

import http_api
from auth_store import AuthStore
from speech_queue import SpeechQueue
from test_auth_api import FakeHandler


class SpeechLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.path = Path(self.temp_dir.name) / "auth.sqlite3"
        self.store_key = Fernet.generate_key().decode("ascii")
        self.store = AuthStore(self.store_key, self.path)
        self.app, self.app_key = self.store.register_app("first app")
        self.other, self.other_key = self.store.register_app("second app")
        self.calls: list[str] = []
        self.speech_hook = None
        self.logger = logging.getLogger(f"test.mispeaker.logs.{id(self)}")
        self.logger.addHandler(logging.NullHandler())
        self.logger.propagate = False
        self.queue = self.make_queue()

    def fake_speak(self, text, _config) -> None:
        self.calls.append(text)
        if self.speech_hook is not None:
            self.speech_hook(text)

    def make_queue(self, config=None, sleep_fn=None) -> SpeechQueue:
        queue = SpeechQueue(
            self.store,
            config or {},
            self.fake_speak,
            sleep_fn=sleep_fn if sleep_fn is not None else lambda _seconds: None,
            logger=self.logger,
        )
        self.addCleanup(queue.shutdown)
        return queue

    def send(self, text="hello", other=False, queue=None):
        app = self.other if other else self.app
        key = self.other_key if other else self.app_key
        raw = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
        timestamp = str(int(time.time()))
        nonce = secrets.token_urlsafe(18)
        handler = FakeHandler(
            self.store,
            "POST",
            "/speak",
            raw,
            {
                "X-App-Id": app["app_id"],
                "X-Timestamp": timestamp,
                "X-Nonce": nonce,
                "X-Signature": http_api.sign_speak_request(key, timestamp, nonce, raw),
            },
            speech_queue=queue or self.queue,
        )
        handler.do_POST()
        return handler.status, json.loads(handler.wfile.getvalue())

    def get(self, params=None, query=None, auth="Bearer test-management-token"):
        path = "/admin/logs"
        if query is not None:
            path += "?" + query
        elif params:
            path += "?" + urlencode(params)
        headers = {} if auth is None else {"Authorization": auth}
        handler = FakeHandler(self.store, "GET", path, headers=headers, speech_queue=self.queue)
        handler.do_GET()
        return handler.status, json.loads(handler.wfile.getvalue())

    def logs(self, **params):
        status, data = self.get(params)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        return data

    def idle(self, queue=None):
        self.assertTrue((queue or self.queue).wait_until_idle(timeout=3))

    def hold_first(self):
        started = threading.Event()
        release = threading.Event()

        def hook(text):
            if text == "hold":
                started.set()
                release.wait(5)

        self.speech_hook = hook
        self.addCleanup(release.set)
        status, _ = self.send("hold")
        self.assertEqual(status, 202)
        self.assertTrue(started.wait(2))
        return release

    def seed(self, index, app=None, status="queued"):
        app = app or self.app
        queue_id = f"seed_{index}"
        self.store.record_speech_enqueued(queue_id, app["app_id"], app["name"], f"text {index}")
        if status != "queued":
            self.store.update_speech_log(queue_id, status, error=None if status == "spoken" else status)
        return queue_id

    def test_enqueued_speech_is_recorded_then_marked_spoken(self):
        self.assertEqual(self.logs(), {"ok": True, "logs": [], "next_before_id": None, "has_more": False})
        release = self.hold_first()
        status, data = self.send("  第二条播报  ", other=True)
        self.assertEqual(status, 202)
        logs = self.logs()["logs"]
        self.assertEqual([item["status"] for item in logs], ["queued", "queued"])
        item = logs[0]
        self.assertEqual(item["queue_id"], data["queue_id"])
        self.assertEqual(item["app_id"], self.other["app_id"])
        self.assertEqual(item["app_name"], "second app")
        self.assertEqual(item["text"], "第二条播报")
        self.assertTrue(item["created_at"])
        self.assertIsNone(item["finished_at"])
        self.assertIsNone(item["error"])
        release.set()
        self.idle()
        for item in self.logs()["logs"]:
            self.assertEqual(item["status"], "spoken")
            self.assertTrue(item["finished_at"])
            self.assertIsNone(item["error"])
        self.assertEqual(self.calls, ["hold", "第二条播报"])

    def test_global_and_app_disable_are_recorded_as_skipped(self):
        release = self.hold_first()
        self.assertEqual(self.send("other", other=True)[0], 202)
        self.store.set_app_enabled(self.other["app_id"], False)
        release.set()
        self.idle()
        item = self.logs(app_id=self.other["app_id"])["logs"][0]
        self.assertEqual(item["status"], "skipped")
        self.assertIn("应用已停用", item["error"])
        self.assertTrue(item["finished_at"])

        started = threading.Event()
        release2 = threading.Event()
        self.addCleanup(release2.set)

        def hook(text):
            if text == "hold again":
                started.set()
                release2.wait(5)

        self.speech_hook = hook
        self.send("hold again")
        self.assertTrue(started.wait(2))
        self.send("global skip")
        self.store.set_speech_enabled(False)
        release2.set()
        self.idle()
        item = self.logs()["logs"][0]
        self.assertEqual(item["text"], "global skip")
        self.assertEqual(item["status"], "skipped")
        self.assertIn("全局播报已关闭", item["error"])
        self.assertNotIn("other", self.calls)
        self.assertNotIn("global skip", self.calls)

    def test_failed_retry_and_successful_retry(self):
        def hook(text):
            if text == "fail":
                raise RuntimeError("private cloud response")
            if text == "retry" and self.calls.count("retry") == 1:
                raise RuntimeError("temporary failure")

        self.speech_hook = hook
        self.assertEqual(self.send("fail")[0], 202)
        self.assertEqual(self.send("retry")[0], 202)
        self.idle()
        logs = {item["text"]: item for item in self.logs()["logs"]}
        self.assertEqual(logs["fail"]["status"], "failed")
        self.assertIn("RuntimeError", logs["fail"]["error"])
        self.assertNotIn("private cloud response", logs["fail"]["error"])
        self.assertTrue(logs["fail"]["finished_at"])
        self.assertEqual(logs["retry"]["status"], "spoken")
        self.assertIsNone(logs["retry"]["error"])
        self.assertEqual(self.calls, ["fail", "fail", "retry", "retry"])

    def test_shutdown_marks_abandoned_pending_items_skipped(self):
        release = self.hold_first()
        self.send("pending one")
        self.send("pending two")
        self.assertFalse(self.queue.shutdown(timeout=0.01))
        logs = self.logs()["logs"]
        self.assertEqual([item["status"] for item in logs[:2]], ["skipped", "skipped"])
        for item in logs[:2]:
            self.assertIn("服务停止", item["error"])
            self.assertTrue(item["finished_at"])
        release.set()
        self.queue._worker.join(timeout=2)
        self.assertEqual(self.calls, ["hold"])

    def test_rejected_requests_are_not_recorded(self):
        self.assertEqual(self.send("")[0], 400)
        self.store.set_speech_enabled(False)
        self.assertEqual(self.send("disabled")[0], 403)
        self.assertEqual(self.logs()["logs"], [])
        self.store.set_speech_enabled(True)

        self.queue.shutdown()
        self.queue = self.make_queue({"max_queue_size": 1})
        release = self.hold_first()
        self.assertEqual(self.send("pending")[0], 202)
        self.assertEqual(self.send("overflow")[0], 503)
        self.assertEqual([item["text"] for item in self.logs()["logs"]], ["pending", "hold"])
        release.set()
        self.idle()

    def test_log_database_errors_do_not_break_speech(self):
        output = io.StringIO()
        with patch.object(self.store, "record_speech_enqueued", side_effect=sqlite3.OperationalError("locked")):
            with redirect_stdout(output):
                status, data = self.send("initial log failure")
        self.assertEqual(status, 202)
        self.assertTrue(data["ok"])
        self.idle()
        self.assertEqual(self.logs()["logs"], [])

        with patch.object(self.store, "update_speech_log", side_effect=sqlite3.OperationalError("locked")):
            status, _ = self.send("final log failure")
            self.assertEqual(status, 202)
            self.idle()

        self.assertEqual(self.send("after errors")[0], 202)
        self.idle()
        self.assertEqual(self.calls, ["initial log failure", "final log failure", "after errors"])
        self.assertEqual(self.logs()["logs"][0]["status"], "spoken")

    def test_filter_by_app_and_status(self):
        self.seed(1, self.app, "spoken")
        self.seed(2, self.other, "spoken")
        self.seed(3, self.app, "failed")
        self.seed(4, self.other, "skipped")
        self.seed(5, self.app, "queued")
        self.seed(6, self.app, "spoken")

        def texts(**params):
            return [item["text"] for item in self.logs(**params)["logs"]]

        self.assertEqual(texts(app_id=self.app["app_id"]), ["text 6", "text 5", "text 3", "text 1"])
        self.assertEqual(texts(status="spoken"), ["text 6", "text 2", "text 1"])
        self.assertEqual(texts(app_id=self.app["app_id"], status="spoken"), ["text 6", "text 1"])
        self.assertEqual(texts(status="failed"), ["text 3"])
        self.assertEqual(texts(status="skipped"), ["text 4"])
        self.assertEqual(texts(status="queued"), ["text 5"])
        self.assertEqual(texts(app_id="app_unknown123"), [])

    def test_cursor_pagination(self):
        for index in range(1, 56):
            self.seed(index, self.app if index % 2 else self.other, "spoken")
        first = self.logs()
        self.assertEqual(len(first["logs"]), 50)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_before_id"], first["logs"][-1]["id"])
        self.seed(56, self.app, "spoken")
        second = self.logs(before_id=first["next_before_id"])
        self.assertEqual(len(second["logs"]), 5)
        self.assertFalse(second["has_more"])
        self.assertIsNone(second["next_before_id"])
        combined = first["logs"] + second["logs"]
        self.assertEqual([item["id"] for item in combined], list(range(55, 0, -1)))

        seen = []
        params = {"limit": 10, "app_id": self.app["app_id"], "status": "spoken"}
        while True:
            page = self.logs(**params)
            seen.extend(item["id"] for item in page["logs"])
            if not page["has_more"]:
                self.assertIsNone(page["next_before_id"])
                break
            params["before_id"] = page["next_before_id"]
        self.assertEqual(seen, [56, *range(55, 0, -2)])
        self.assertEqual(len(self.logs(limit=1)["logs"]), 1)
        exact = self.logs(limit=56)
        self.assertEqual(len(exact["logs"]), 56)
        self.assertFalse(exact["has_more"])

    def test_retention_keeps_latest_1000_rows(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.executemany(
                "INSERT INTO speech_logs(queue_id, app_id, app_name, text, status, created_at) "
                "VALUES(?, ?, ?, ?, 'spoken', '2027-01-02T00:00:00+00:00')",
                [
                    (f"bulk_{i}", self.app["app_id"], self.app["name"], str(i))
                    for i in range(1, 1001)
                ],
            )
            connection.commit()
        self.seed(1001)
        self.seed(1002)
        with closing(sqlite3.connect(self.path)) as connection:
            count, minimum, maximum = connection.execute(
                "SELECT COUNT(*), MIN(id), MAX(id) FROM speech_logs"
            ).fetchone()
        self.assertEqual((count, minimum, maximum), (1000, 3, 1002))
        self.store.update_speech_log("bulk_1", "failed", error="already pruned")
        self.assertEqual(len(self.store.list_speech_logs(limit=1)[0]), 1)

    def test_existing_database_is_migrated_and_restart_closes_pending_logs(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("DROP TABLE speech_logs")
            connection.commit()
        migrated = AuthStore(self.store_key, self.path)
        self.assertEqual(len(migrated.list_apps()), 2)
        self.assertTrue(migrated.get_speech_enabled())
        self.assertEqual(migrated.list_speech_logs(), ([], None, False))
        self.seed(1, status="spoken")
        self.seed(2)
        reopened = AuthStore(self.store_key, self.path)
        self.assertEqual(len(reopened.list_speech_logs()[0]), 2)
        reopened.close_interrupted_speech_logs()
        logs = reopened.list_speech_logs()[0]
        self.assertEqual([item["status"] for item in logs], ["skipped", "spoken"])
        self.assertIn("服务重启", logs[0]["error"])
        with closing(sqlite3.connect(self.path)) as connection:
            indexes = {row[1] for row in connection.execute("PRAGMA index_list(speech_logs)")}
        self.assertTrue({"idx_speech_logs_id", "idx_speech_logs_app_id"} <= indexes)

    def test_logs_require_management_auth(self):
        self.seed(1)
        for auth in (None, "", "Bearer wrong", "Basic test-management-token"):
            with self.subTest(auth=auth):
                status, data = self.get(auth=auth)
                self.assertEqual(status, 401)
                self.assertEqual(data["error"], "unauthorized")
                self.assertNotIn("logs", data)
        status, _ = self.get(query="limit=invalid", auth=None)
        self.assertEqual(status, 401)
        self.assertEqual(self.get()[0], 200)

    def test_logs_validate_query_parameters(self):
        invalid = [
            ("limit=0", "invalid_limit"),
            ("limit=201", "invalid_limit"),
            ("limit=-1", "invalid_limit"),
            ("limit=abc", "invalid_limit"),
            ("limit=1.5", "invalid_limit"),
            ("limit=", "invalid_limit"),
            ("before_id=0", "invalid_before_id"),
            ("before_id=-2", "invalid_before_id"),
            ("before_id=abc", "invalid_before_id"),
            ("before_id=", "invalid_before_id"),
            ("before_id=9223372036854775808", "invalid_before_id"),
            ("app_id=", "invalid_app_id"),
            ("app_id=invalid", "invalid_app_id"),
            ("status=unknown", "invalid_status"),
            ("status=", "invalid_status"),
            ("limit=1&limit=2", "duplicate_parameter"),
            ("unknown=1", "invalid_query"),
        ]
        for query, error in invalid:
            with self.subTest(query=query):
                status, data = self.get(query=query)
                self.assertEqual(status, 400)
                self.assertEqual(data["error"], error)
        for query in ("limit=1", "limit=200", "before_id=1", "before_id=9223372036854775807"):
            with self.subTest(query=query):
                self.assertEqual(self.get(query=query)[0], 200)


if __name__ == "__main__":
    unittest.main()
