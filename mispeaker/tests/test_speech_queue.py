from __future__ import annotations

import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Callable

from cryptography.fernet import Fernet

from auth_store import AuthStore
from speech_queue import SpeechQueue


class SpeechQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store = AuthStore(
            Fernet.generate_key().decode("ascii"),
            Path(self.temp_dir.name) / "auth.sqlite3",
        )
        self.app, _ = self.store.register_app("queue test")
        self.logger = logging.getLogger(f"test.mispeaker.queue.{id(self)}")
        self.logger.addHandler(logging.NullHandler())
        self.logger.propagate = False

    def make_queue(
        self,
        speak_fn: Callable[[str, dict[str, Any]], Any],
        config: dict[str, Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> SpeechQueue:
        queue = SpeechQueue(
            self.store,
            config or {},
            speak_fn,
            sleep_fn=sleep_fn,
            logger=self.logger,
        )
        self.addCleanup(queue.shutdown)
        return queue

    def test_concurrent_enqueues_are_fifo_and_single_consumer(self) -> None:
        first_started = threading.Event()
        release_first = threading.Event()
        events: list[str] = []
        active = 0
        max_active = 0
        event_lock = threading.Lock()

        def speak(text: str, _config: dict[str, Any]) -> None:
            nonlocal active, max_active
            with event_lock:
                active += 1
                max_active = max(max_active, active)
                events.append(text)
            if text == "anchor":
                first_started.set()
                release_first.wait(2)
            with event_lock:
                active -= 1

        queue = self.make_queue(
            speak,
            {"max_queue_size": 20, "speech_gap_min_seconds": 0, "speech_gap_max_seconds": 0},
            sleep_fn=lambda _seconds: None,
        )
        self.addCleanup(release_first.set)
        queue.enqueue(self.app["app_id"], "anchor")
        self.assertTrue(first_started.wait(1))

        texts = [f"parallel-{index}" for index in range(8)]
        barrier = threading.Barrier(len(texts) + 1)
        receipts: dict[str, Any] = {}
        receipt_lock = threading.Lock()

        def enqueue(text: str) -> None:
            barrier.wait(timeout=2)
            receipt = queue.enqueue(self.app["app_id"], text)
            with receipt_lock:
                receipts[text] = receipt

        producers = [threading.Thread(target=enqueue, args=(text,)) for text in texts]
        for producer in producers:
            producer.start()
        barrier.wait(timeout=2)
        for producer in producers:
            producer.join(timeout=2)
        self.assertTrue(all(not producer.is_alive() for producer in producers))
        self.assertEqual(len(receipts), len(texts))

        fifo_order = [text for text, _ in sorted(receipts.items(), key=lambda item: item[1].queue_position)]
        self.assertEqual([receipts[text].queue_position for text in fifo_order], list(range(2, 10)))
        release_first.set()
        self.assertTrue(queue.wait_until_idle(timeout=3))
        self.assertEqual(events, ["anchor", *fifo_order])
        self.assertEqual(max_active, 1)

    def test_global_disable_skips_an_already_queued_item(self) -> None:
        first_started = threading.Event()
        release_first = threading.Event()
        spoken: list[str] = []

        def speak(text: str, _config: dict[str, Any]) -> None:
            spoken.append(text)
            if text == "hold":
                first_started.set()
                release_first.wait(2)

        queue = self.make_queue(
            speak,
            {"speech_gap_min_seconds": 0, "speech_gap_max_seconds": 0},
            sleep_fn=lambda _seconds: None,
        )
        self.addCleanup(release_first.set)
        queue.enqueue(self.app["app_id"], "hold")
        self.assertTrue(first_started.wait(1))
        queue.enqueue(self.app["app_id"], "skip after global disable")
        self.store.set_speech_enabled(False)
        release_first.set()

        self.assertTrue(queue.wait_until_idle(timeout=2))
        self.assertEqual(spoken, ["hold"])

    def test_app_disable_skips_an_already_queued_item(self) -> None:
        first_started = threading.Event()
        release_first = threading.Event()
        spoken: list[str] = []

        def speak(text: str, _config: dict[str, Any]) -> None:
            spoken.append(text)
            if text == "hold":
                first_started.set()
                release_first.wait(2)

        queue = self.make_queue(
            speak,
            {"speech_gap_min_seconds": 0, "speech_gap_max_seconds": 0},
            sleep_fn=lambda _seconds: None,
        )
        self.addCleanup(release_first.set)
        queue.enqueue(self.app["app_id"], "hold")
        self.assertTrue(first_started.wait(1))
        queue.enqueue(self.app["app_id"], "skip after app disable")
        self.store.set_app_enabled(self.app["app_id"], False)
        release_first.set()

        self.assertTrue(queue.wait_until_idle(timeout=2))
        self.assertEqual(spoken, ["hold"])

    def test_failure_retries_once_then_next_item_runs(self) -> None:
        calls: list[str] = []
        sleeps: list[float] = []

        def speak(text: str, _config: dict[str, Any]) -> None:
            calls.append(text)
            if text == "bad":
                raise RuntimeError("mock TTS failure")

        queue = self.make_queue(
            speak,
            {
                "speech_retry_delay_seconds": 2,
                "speech_gap_base_seconds": 1.5,
                "speech_gap_per_char_seconds": 0.22,
                "speech_gap_min_seconds": 2,
                "speech_gap_max_seconds": 15,
            },
            sleep_fn=sleeps.append,
        )
        queue.enqueue(self.app["app_id"], "bad")
        queue.enqueue(self.app["app_id"], "good")

        self.assertTrue(queue.wait_until_idle(timeout=2))
        self.assertEqual(calls, ["bad", "bad", "good"])
        self.assertEqual(len(sleeps), 2)
        self.assertAlmostEqual(sleeps[0], 2.0)
        self.assertAlmostEqual(sleeps[1], 1.5 + len("good") * 0.22)

    def test_app_disable_during_retry_backoff_prevents_retry(self) -> None:
        retry_waiting = threading.Event()
        release_retry = threading.Event()
        calls: list[str] = []

        def fail(_text: str, _config: dict[str, Any]) -> None:
            calls.append("attempt")
            raise RuntimeError("mock TTS failure")

        def hold_retry(_seconds: float) -> None:
            retry_waiting.set()
            release_retry.wait(2)

        queue = self.make_queue(fail, {"speech_retry_delay_seconds": 2}, sleep_fn=hold_retry)
        self.addCleanup(release_retry.set)
        queue.enqueue(self.app["app_id"], "one try only after disable")
        self.assertTrue(retry_waiting.wait(1))
        self.store.set_app_enabled(self.app["app_id"], False)
        release_retry.set()

        self.assertTrue(queue.wait_until_idle(timeout=2))
        self.assertEqual(calls, ["attempt"])

    def test_successful_speech_waits_using_configured_text_length_formula(self) -> None:
        spoken: list[str] = []
        sleeps: list[float] = []

        def speak(text: str, _config: dict[str, Any]) -> None:
            spoken.append(text)

        queue = self.make_queue(
            speak,
            {
                "speech_gap_base_seconds": 1.5,
                "speech_gap_per_char_seconds": 0.22,
                "speech_gap_min_seconds": 2,
                "speech_gap_max_seconds": 15,
            },
            sleep_fn=sleeps.append,
        )
        queue.enqueue(self.app["app_id"], "hey")
        queue.enqueue(self.app["app_id"], "world")

        self.assertTrue(queue.wait_until_idle(timeout=2))
        self.assertEqual(spoken, ["hey", "world"])
        self.assertEqual(len(sleeps), 2)
        self.assertAlmostEqual(sleeps[0], 2.16)
        self.assertAlmostEqual(sleeps[1], 2.60)
        self.assertAlmostEqual(queue.gap_seconds(1000), 15.0)

    def test_shutdown_is_bounded_and_abandons_pending_items(self) -> None:
        started = threading.Event()
        release = threading.Event()
        spoken: list[str] = []

        def hold(text: str, _config: dict[str, Any]) -> None:
            spoken.append(text)
            started.set()
            release.wait(2)

        queue = self.make_queue(hold)
        self.addCleanup(release.set)
        queue.enqueue(self.app["app_id"], "active")
        self.assertTrue(started.wait(1))
        queue.enqueue(self.app["app_id"], "pending")

        before = time.monotonic()
        stopped = queue.shutdown(timeout=0.01)
        elapsed = time.monotonic() - before
        release.set()
        queue._worker.join(timeout=1)

        self.assertLess(elapsed, 1.5)
        self.assertEqual(queue.queue_size, 0)
        self.assertFalse(queue._worker.is_alive())
        self.assertFalse(stopped)
        self.assertEqual(spoken, ["active"])


if __name__ == "__main__":
    unittest.main()
