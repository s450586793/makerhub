"""Tests for EventHub LISTEN/NOTIFY wakeup and resumable SSE streaming."""

from __future__ import annotations

import asyncio
import threading

from makerhub.core.config import get_settings
from makerhub.core.db import session_scope
from makerhub.jobs.events import EventHub, psycopg_dsn, publish, sse_stream


class StubWaiter:
    def __init__(self) -> None:
        self.closed = False

    async def wait(self, timeout: float = 15) -> bool:
        return False

    def close(self) -> None:
        self.closed = True


def _collect(last_id: int, prefixes: tuple[str, ...], rounds: int):
    async def run():
        n = {"i": 0}

        async def disconnected() -> bool:
            n["i"] += 1
            return n["i"] > rounds

        w = StubWaiter()
        out = [
            c
            async for c in sse_stream(
                last_id=last_id,
                prefixes=prefixes,
                is_disconnected=disconnected,
                waiter=w,
            )
        ]
        return out, w

    return asyncio.run(run())


def test_stream_sends_ready_then_matching_events_then_ping():
    with session_scope() as s:
        a = publish(s, "job.updated", {"id": 1})
        publish(s, "gate.updated", {"site": "cn"})
    out, w = _collect(0, ("job.",), rounds=2)
    assert out[0] == "event: ready\ndata: {}\n\n"
    assert out[1] == f'id: {a}\nevent: job.updated\ndata: {{"id": 1}}\n\n'
    assert out[2] == ": ping\n\n" and len(out) == 3 and w.closed


def test_stream_resumes_after_last_id():
    with session_scope() as s:
        a = publish(s, "job.updated", {"n": 1})
        b = publish(s, "job.updated", {"n": 2})
    out, _ = _collect(a, ("job.",), rounds=1)
    assert [c for c in out if c.startswith("id:")] == [
        f'id: {b}\nevent: job.updated\ndata: {{"n": 2}}\n\n'
    ]


def test_hub_wakes_waiter_on_notify():
    hub = EventHub(psycopg_dsn(get_settings().database_url))
    hub.start()

    async def run() -> bool:
        waiter = hub.subscribe()
        await asyncio.sleep(0.5)  # 等 LISTEN 建立

        def pub() -> None:
            with session_scope() as s:
                publish(s, "job.created", {"id": 9})

        threading.Thread(target=pub).start()
        try:
            return await waiter.wait(timeout=5)
        finally:
            waiter.close()

    try:
        assert asyncio.run(run()) is True
    finally:
        hub.stop()
