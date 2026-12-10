"""tick_once puts the least-recently-spawned board first so the host cap can't starve a quiet board."""
from types import SimpleNamespace

from gateway import kanban_watchers_dispatcher as kwd


def test_busy_board_goes_last_after_it_spawns(monkeypatch):
    settings = kwd._DispatcherSettings(60.0, None, None, 2, 0, True, None, None)
    d = kwd._KanbanDispatcher(object(), settings)
    monkeypatch.setattr(d, "_board_slugs", lambda: ["busy", "q1", "q2"])
    order = []

    def tick(slug, probe_ready=False):
        order.append(slug)
        return SimpleNamespace(spawned=[1]) if slug == "busy" else None

    monkeypatch.setattr(d, "tick_once_for_board", tick)
    d.tick_once()
    d.tick_once()
    assert order == ["busy", "q1", "q2", "q1", "q2", "busy"]


def test_stall_warning_names_the_gate(caplog):
    settings = kwd._DispatcherSettings(60.0, None, 6, 2, 0, True, 3, 2)
    d = kwd._KanbanDispatcher(object(), settings)
    d.note_board_outcome("b", True, False, now=0.0, gate="builder_reserve")
    with caplog.at_level("WARNING"):
        assert d.note_board_outcome("b", True, False, now=10_000.0, gate="builder_reserve")
    assert "gate=builder_reserve" in caplog.text
