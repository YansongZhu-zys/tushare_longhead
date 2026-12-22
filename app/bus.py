from __future__ import annotations

import asyncio
import json
import queue
import threading
import uuid
from collections import defaultdict, deque
from typing import Any

from .config import now_iso
from .db import session_scope, stable_hash
from .models import OutboxEvent


class EventBus:
    """In-process fan-out for SSE with an async persistent outbox writer for Last-Event-ID replay.

    Outbox rows are written by a dedicated background thread: publishing never opens a second
    DB session inside a caller's open transaction (which would self-deadlock on SQLite).
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._lock = threading.Lock()
        self._recent: deque[dict] = deque(maxlen=400)
        self._seq = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self.connection_count = 0
        self.last_market_event_at = ""
        self._outbox_queue: queue.Queue[dict] = queue.Queue(maxsize=4000)
        self._writer_started = False
        self.outbox_written = 0
        self.outbox_dropped = 0

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _remember(self, event: dict) -> None:
        with self._lock:
            self._recent.append(event)

    def _ensure_writer(self) -> None:
        if self._writer_started:
            return
        with self._lock:
            if self._writer_started:
                return
            self._writer_started = True
            t = threading.Thread(target=self._outbox_writer, name="outbox-writer", daemon=True)
            t.start()

    def _outbox_writer(self) -> None:
        import logging
        import time

        log = logging.getLogger("ashare.bus")
        while True:
            envelope = self._outbox_queue.get()
            items = [envelope]
            try:
                while len(items) < 30:
                    items.append(self._outbox_queue.get_nowait())
            except queue.Empty:
                pass
            for attempt in range(2):
                try:
                    with session_scope() as db:
                        for env in items:
                            db.add(OutboxEvent(
                                event_id=env["id"], seq=env["seq"], type=env["type"], channel=env["channel"],
                                payload=env, created_at=env["occurred_at"], published_at=now_iso(),
                            ))
                    self.outbox_written += len(items)
                    break
                except Exception as exc:  # SQLite busy or transient error: retry once, never crash SSE
                    time.sleep(0.15)
                    if attempt == 1:
                        self.outbox_dropped += len(items)
                        log.warning("outbox persist skipped: %s", type(exc).__name__)

    def publish(self, event_type: str, data: Any, channels: list[str] | None = None, source: str = "system", data_mode: str = "demo") -> dict:
        channels = channels or ["market"]
        with self._lock:
            self._seq += 1
            seq = self._seq
        event_id = f"evt_{uuid.uuid4().hex[:16]}"
        envelope = {
            "id": event_id,
            "seq": seq,
            "type": event_type,
            "schema_version": 1,
            "occurred_at": now_iso(),
            "data_mode": data_mode,
            "source": source,
            "channel": channels[0],
            "channels": channels,
            "data": data,
        }
        self._remember(envelope)
        # Non-blocking asynchronous outbox persistence; SSE delivery must never wait on the DB.
        try:
            self._ensure_writer()
            self._outbox_queue.put_nowait(envelope)
        except Exception:
            self.outbox_dropped += 1
        if event_type.startswith(("market.", "quotes.", "anomaly.", "ranking.", "limit.", "news.")):
            self.last_market_event_at = envelope["occurred_at"]
        targets: set[asyncio.Queue] = set()
        for ch in channels + ["*"]:
            targets.update(self._subscribers.get(ch, set()))
        if not targets:
            return envelope
        loop = self._loop
        for q in targets:
            try:
                if loop and loop.is_running():
                    loop.call_soon_threadsafe(self._put_nowait, q, envelope)
                else:
                    q.put_nowait(envelope)
            except Exception:
                pass
        return envelope

    @staticmethod
    def _put_nowait(q: asyncio.Queue, event: dict) -> None:
        try:
            if q.full():
                try:
                    q.get_nowait()
                except Exception:
                    pass
            q.put_nowait(event)
        except Exception:
            pass

    def subscribe(self, channels: list[str]) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            for ch in set(channels + ["*"]):
                self._subscribers[ch].add(q)
            self.connection_count += 1
        return q

    def unsubscribe(self, channels: list[str], q: asyncio.Queue) -> None:
        with self._lock:
            for ch in set(channels + ["*"]):
                self._subscribers[ch].discard(q)
            self.connection_count = max(0, self.connection_count - 1)

    def recent(self, since_seq: int | None = None, limit: int = 100) -> list[dict]:
        with self._lock:
            items = list(self._recent)
        if since_seq is not None:
            items = [e for e in items if e.get("seq", 0) > since_seq]
        return items[-limit:]


bus = EventBus()
