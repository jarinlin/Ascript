from __future__ import annotations

import asyncio
import inspect
import logging
import secrets
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from auth_store import AuthStore

DEFAULT_MAX_QUEUE_SIZE = 50
MAX_CONFIGURED_QUEUE_SIZE = 1000
DEFAULT_RETRY_DELAY_SECONDS = 2.0
DEFAULT_SHUTDOWN_TIMEOUT_SECONDS = 10.0


class QueueFullError(Exception):
    """Raised when no pending queue slot is available."""


class QueueStoppingError(Exception):
    """Raised when the service is shutting down and no longer accepts work."""


@dataclass(frozen=True)
class QueueReceipt:
    queue_id: str
    queue_position: int
    queue_size: int


@dataclass(frozen=True)
class SpeechTask:
    queue_id: str
    app_id: str
    text: str
    log_history: bool = False


class SpeechQueue:
    """One in-memory FIFO consumer for serialized speaker playback."""

    def __init__(
        self,
        store: AuthStore,
        config: dict[str, Any],
        speak_fn: Callable[[str, dict[str, Any]], Awaitable[None] | None],
        *,
        sleep_fn: Callable[[float], None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.store = store
        self.config = config
        self.speak_fn = speak_fn
        self.sleep_fn = sleep_fn
        self.logger = logger or logging.getLogger("mispeaker.queue")

        self.max_queue_size = self._read_int(
            "max_queue_size", DEFAULT_MAX_QUEUE_SIZE, 1, MAX_CONFIGURED_QUEUE_SIZE
        )
        self.retry_delay_seconds = self._read_number(
            "speech_retry_delay_seconds", DEFAULT_RETRY_DELAY_SECONDS, 0.0, 30.0
        )
        self.gap_base_seconds = self._read_number("speech_gap_base_seconds", 1.5, 0.0, 60.0)
        self.gap_per_char_seconds = self._read_number(
            "speech_gap_per_char_seconds", 0.22, 0.0, 2.0
        )
        self.gap_min_seconds = self._read_number("speech_gap_min_seconds", 2.0, 0.0, 60.0)
        self.gap_max_seconds = self._read_number("speech_gap_max_seconds", 15.0, 0.0, 60.0)
        if self.gap_max_seconds < self.gap_min_seconds:
            self.gap_min_seconds, self.gap_max_seconds = 2.0, 15.0

        self._pending: deque[SpeechTask] = deque()
        self._condition = threading.Condition()
        self._speaking = False
        self._stopping = False
        self._cancel_wait = threading.Event()
        self._worker = threading.Thread(
            target=self._run,
            name="mispeaker-speech-queue",
            daemon=True,
        )
        self._worker.start()

    def _read_number(self, key: str, default: float, minimum: float, maximum: float) -> float:
        value = self.config.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        return min(max(float(value), minimum), maximum)

    def _read_int(self, key: str, default: int, minimum: int, maximum: int) -> int:
        value = self.config.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int):
            return default
        return min(max(value, minimum), maximum)

    @property
    def queue_size(self) -> int:
        """Number of pending tasks, excluding the task currently being spoken."""
        with self._condition:
            return len(self._pending)

    @property
    def speaking(self) -> bool:
        with self._condition:
            return self._speaking

    def gap_seconds(self, text_length: int) -> float:
        suggested = self.gap_base_seconds + max(0, text_length) * self.gap_per_char_seconds
        return min(max(suggested, self.gap_min_seconds), self.gap_max_seconds)

    def enqueue(
        self,
        app_id: str,
        text: str,
        *,
        on_enqueued: Callable[[str], None] | None = None,
    ) -> QueueReceipt:
        with self._condition:
            if self._stopping:
                raise QueueStoppingError
            if len(self._pending) >= self.max_queue_size:
                raise QueueFullError
            queue_id = "q_" + secrets.token_urlsafe(12)
            task = SpeechTask(
                queue_id=queue_id,
                app_id=app_id,
                text=text,
                log_history=on_enqueued is not None,
            )
            # Persist history before publishing the task, so a fast consumer
            # cannot update the final status before the initial row exists.
            if on_enqueued is not None:
                try:
                    on_enqueued(queue_id)
                except Exception as exc:
                    self.logger.warning("Speech history write failed for %s (%s)", queue_id, type(exc).__name__)
            self._pending.append(task)
            queue_size = len(self._pending)
            queue_position = queue_size + (1 if self._speaking else 0)
            self._condition.notify()
            return QueueReceipt(task.queue_id, queue_position, queue_size)

    def wait_until_idle(self, timeout: float | None = None) -> bool:
        with self._condition:
            return self._condition.wait_for(
                lambda: not self._pending and not self._speaking,
                timeout=timeout,
            )

    def _pause(self, seconds: float) -> bool:
        if self._cancel_wait.is_set():
            return False
        if self.sleep_fn is not None:
            self.sleep_fn(seconds)
            return not self._cancel_wait.is_set()
        return not self._cancel_wait.wait(seconds)

    def _record_result(self, task: SpeechTask, status: str, error: str | None = None) -> None:
        if not task.log_history:
            return
        try:
            self.store.update_speech_log(task.queue_id, status, error=error)
        except Exception as exc:
            self.logger.warning(
                "Speech history update failed for %s (%s)", task.queue_id, type(exc).__name__
            )

    def _skip_reason(self, task: SpeechTask) -> str | None:
        policy = self.store.speech_policy(task.app_id)
        if policy is None:
            self.logger.warning("Skipping queue item %s because its app no longer exists", task.queue_id)
            return "应用已不存在，未播报"
        global_enabled, app_enabled = policy
        if not global_enabled or not app_enabled:
            self.logger.info("Skipping queue item %s because speech is disabled", task.queue_id)
            if not global_enabled:
                return "全局播报已关闭，未播报"
            return "应用已停用，未播报"
        return None

    def _policy_allows_speech(self, task: SpeechTask) -> bool:
        return self._skip_reason(task) is None

    def _process(self, task: SpeechTask) -> None:
        for attempt in range(2):
            reason = self._skip_reason(task)
            if reason is not None:
                self._record_result(task, "skipped", reason)
                return
            try:
                result = self.speak_fn(task.text, self.config)
                if inspect.isawaitable(result):
                    asyncio.run(result)
            except Exception as exc:
                if attempt == 0:
                    self.logger.warning(
                        "Speech queue item %s failed; retrying once after %.1f seconds",
                        task.queue_id,
                        self.retry_delay_seconds,
                    )
                    if self._pause(self.retry_delay_seconds):
                        continue
                    self._record_result(task, "skipped", "服务停止，未重试播报")
                    return
                self.logger.exception("Speech queue item %s failed after retry", task.queue_id)
                self._record_result(task, "failed", f"播报失败，重试后仍未成功（{type(exc).__name__}）")
                return
            self._record_result(task, "spoken")
            self._pause(self.gap_seconds(len(task.text)))
            return

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._pending and not self._stopping:
                    self._condition.wait()
                if self._stopping and not self._pending:
                    return
                task = self._pending.popleft()
                self._speaking = True
                self._condition.notify_all()

            try:
                self._process(task)
            except Exception as exc:
                self.logger.exception("Unexpected failure for speech queue item %s", task.queue_id)
                self._record_result(task, "failed", f"播报处理异常（{type(exc).__name__}）")
            finally:
                with self._condition:
                    self._speaking = False
                    self._condition.notify_all()

    def shutdown(self, timeout: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
        """Stop accepting work and drain for a bounded time, then abandon pending work."""
        with self._condition:
            self._stopping = True
            self._condition.notify_all()

        self._worker.join(timeout=max(0.0, timeout))
        if self._worker.is_alive():
            with self._condition:
                abandoned_tasks = list(self._pending)
                abandoned = len(abandoned_tasks)
                self._pending.clear()
                self._cancel_wait.set()
                self._condition.notify_all()
            for task in abandoned_tasks:
                self._record_result(task, "skipped", "服务停止，排队任务未播报")
            self.logger.warning(
                "Speech queue shutdown timed out; %d pending item(s) abandoned",
                abandoned,
            )
            self._worker.join(timeout=1.0)
        return not self._worker.is_alive()
