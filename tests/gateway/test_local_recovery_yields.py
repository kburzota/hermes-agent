"""Startup recovery of a large receipt set returns to the event loop between receipts (Dec 26 2026
crash loop: ~20k receipts walked synchronously outlasted the liveness watchdog)."""
import asyncio
from types import SimpleNamespace

from gateway import session_local_recovery as slr


def test_large_receipt_set_keeps_loop_turning(monkeypatch):
    n = 2000
    monkeypatch.setattr(slr, "local_receipt_ids", lambda authority: [f"s{i}" for i in range(n)])
    seen = []
    monkeypatch.setattr(slr, "_recover_one", lambda authority, sid, schedule: seen.append(sid))

    async def run():
        ticks = 0

        async def heartbeat():  # stands in for the watchdog's liveness probe
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0)

        hb = asyncio.create_task(heartbeat())
        await slr.recover_local_sessions_yielding(SimpleNamespace(), schedule=False)
        hb.cancel()
        return ticks

    ticks = asyncio.run(run())
    assert len(seen) == n
    assert ticks >= n  # a sync walk would leave the heartbeat at 0-1 ticks
