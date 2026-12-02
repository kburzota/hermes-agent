"""One busy board must not hold the whole host cap while others have ready cards."""

from __future__ import annotations

from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    return home


def _run(board_conn, spawns, **kw):
    return kbd.dispatch_once(
        board_conn, spawn_fn=lambda t, w, b=None: spawns.append(t.id) or 42, **kw
    )


def test_busy_board_yields_slot_to_starved_board(kanban_home, all_assignees_spawnable):
    kb.create_board("busy")
    with kbc.connect(board="busy") as conn:
        for i in range(2):  # fills cap=2
            assert kb.claim_task(conn, kb.create_task(conn, title=f"r{i}", assignee="alice"))
        kb.create_task(conn, title="more", assignee="alice")
    with kbc.connect() as conn:  # default board waits with 0 running
        kb.create_task(conn, title="starved", assignee="alice")

    # Cap frees one slot (cap=3, 2 running): busy board is at share (ceil(3/2)=2) -> holds back.
    spawns: list = []
    with kbc.connect(board="busy") as conn:
        _run(conn, spawns, max_in_progress=3, board="busy")
    assert not spawns
    with kbc.connect() as conn:
        _run(conn, spawns, max_in_progress=3)
    assert len(spawns) == 1


def test_no_limit_when_nobody_waits(kanban_home, all_assignees_spawnable):
    kb.create_board("busy")
    with kbc.connect(board="busy") as conn:
        assert kb.claim_task(conn, kb.create_task(conn, title="r", assignee="alice"))
        for i in range(3):
            kb.create_task(conn, title=f"w{i}", assignee="alice")
    spawns: list = []
    with kbc.connect(board="busy") as conn:
        _run(conn, spawns, max_in_progress=3, board="busy")
    assert len(spawns) == 2  # work-conserving: uses the whole remaining budget
