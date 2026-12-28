"""Per-account cooldown after a quota-wall exit: one probe per window (agent-kit#162)."""

from __future__ import annotations

import json
import time

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS", "300")
    kb.init_db()
    with kbc.connect() as c:
        yield c


def _run(conn, tid, profile, outcome, ago, meta=None):
    """A run that ended ``ago`` seconds ago (``outcome=None`` = still running)."""
    now = int(time.time())
    conn.execute(
        "INSERT INTO task_runs (task_id, profile, status, started_at, ended_at, outcome, metadata) "
        "VALUES (?,?,?,?,?,?,?)",
        (tid, profile, "running" if outcome is None else "done", now - ago - 60,
         None if outcome is None else now - ago, outcome, json.dumps(meta) if meta else None),
    )
    conn.commit()


def _guard(conn, tid):
    return kbd.check_respawn_guard(conn, tid)


def test_wall_holds_other_cards_of_the_account_only(conn):
    a1 = kb.create_task(conn, title="a1", assignee="odetta")
    a2 = kb.create_task(conn, title="a2", assignee="odetta")
    b = kb.create_task(conn, title="b", assignee="rick")
    _run(conn, a1, "odetta", "rate_limited", ago=10)
    assert _guard(conn, a2) == "quota_wall_cooldown"
    assert _guard(conn, b) is None  # other accounts keep their slots


def test_probe_after_window_then_rest_held_while_in_flight(conn):
    a1 = kb.create_task(conn, title="a1", assignee="odetta")
    a2 = kb.create_task(conn, title="a2", assignee="odetta")
    _run(conn, a1, "odetta", "rate_limited", ago=400)  # 300s window lapsed
    assert _guard(conn, a2) is None  # the probe
    _run(conn, a2, "odetta", None, ago=0)  # probe now running
    assert _guard(conn, a1) == "quota_wall_cooldown"


def test_backoff_doubles_per_consecutive_exit_and_caps(conn):
    a = kb.create_task(conn, title="a", assignee="odetta")
    c = kb.create_task(conn, title="c", assignee="odetta")
    _run(conn, a, "odetta", "rate_limited", ago=700)
    _run(conn, a, "odetta", "rate_limited", ago=400)  # streak 2 -> 600s window
    assert _guard(conn, c) == "quota_wall_cooldown"
    _run(conn, a, "odetta", "rate_limited", ago=10)
    for _ in range(8):
        _run(conn, a, "odetta", "rate_limited", ago=1799 - 0)
    assert kbd._quota_wall_cooldown(conn, "odetta", int(time.time()) + 1900) is False  # cap 1800s


@pytest.mark.parametrize("outcome,meta", [
    ("completed", None), ("crashed", None), ("rate_limited", {"exit_kind": "owner_lost"}),
])
def test_other_outcome_ends_the_wall(conn, outcome, meta):
    a1 = kb.create_task(conn, title="a1", assignee="odetta")
    a2 = kb.create_task(conn, title="a2", assignee="odetta")
    _run(conn, a1, "odetta", "rate_limited", ago=20)
    _run(conn, a1, "odetta", outcome, ago=5, meta=meta)
    assert _guard(conn, a2) is None


def test_cooldown_zero_disables(conn, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS", "0")
    a1 = kb.create_task(conn, title="a1", assignee="odetta")
    a2 = kb.create_task(conn, title="a2", assignee="odetta")
    _run(conn, a1, "odetta", "rate_limited", ago=1)
    assert _guard(conn, a2) is None
