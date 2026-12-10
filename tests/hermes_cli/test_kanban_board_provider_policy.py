"""Board provider_policy + per-card fallback_override (pr-chain#489)."""
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli.kanban_db_connect import connect

ALLOW = {"provider": "openai-codex", "model": "gpt-6.2-sol", "ref": "B-D49 / D-011"}
CHAIN = "openai-codex:gpt-6.2-sol"


@pytest.fixture
def env(tmp_path, monkeypatch):
    profile = tmp_path / "profiles" / "elias"
    profile.mkdir(parents=True)
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(profile))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    monkeypatch.setattr("hermes_cli.profiles.resolve_profile_env", lambda name: str(profile))
    import sys, types
    monkeypatch.setitem(sys.modules, "gateway.run",  # the real one runs hermes_bootstrap against the install
                        types.SimpleNamespace(_resolve_gateway_model=lambda cfg: "m"))
    ws = tmp_path / "ws"
    ws.mkdir()
    for slug, pol in (("open", None),
                      ("client", {"providers": ["claude-p"], "allow_fallback": [ALLOW]}),
                      ("claude-only", {"providers": ["claude-p"], "allow_fallback": []})):
        kb.create_board(slug)
        if pol:
            p = kb.board_metadata_path(slug)
            p.write_text(json.dumps({**json.loads(p.read_text()), "provider_policy": pol}))
    return SimpleNamespace(profile=profile, ws=str(ws))


def _card(env, board, **kw):
    with closing(connect(board=board)) as conn:
        tid = kb.create_task(conn, title="t", body="b", assignee="elias", board=board,
                             workspace_kind="dir", workspace_path=env.ws, **kw)
        kb.recompute_ready(conn)
        return kb.claim_task(conn, tid)


def _policy(env, board, task, config):
    from gateway.session_contract import Principal
    from gateway.session_kanban import build_kanban_policy
    actor = Principal("owner", str(env.profile), frozenset({"session:create"}), "transport")
    conn = SimpleNamespace(authority=SimpleNamespace(profile_id=str(env.profile)), actor=actor, native_owner=True)
    params = dict(board=board, task_id=task.id, run_id=task.current_run_id, claim_lock=task.claim_lock)
    return build_kanban_policy(conn, params, config)[0]


def _chain(policy):
    from gateway.session_worker_construct import _fallback_chain
    return _fallback_chain(SimpleNamespace(runner=None), policy)


PROFILE_CFG = {"model": {"default": "m", "provider": "claude-p"},
               "fallback_providers": [{"provider": "openrouter", "model": "x"}]}


def test_policy_board_strips_profile_chain(env):
    assert _chain(_policy(env, "client", _card(env, "client"), PROFILE_CFG)) is None


def test_policy_board_worker_config_has_no_profile_chain(env):
    p = _policy(env, "client", _card(env, "client"), PROFILE_CFG)
    assert p.config()["fallback_providers"] == []
    t = _card(env, "client", fallback=[CHAIN])
    assert _policy(env, "client", t, PROFILE_CFG).config()["fallback_providers"] == [{"provider": "openai-codex", "model": "gpt-6.2-sol"}]


def test_card_override_is_the_chain_on_policy_board(env):
    t = _card(env, "client", fallback=[CHAIN])
    assert t.fallback_override == [CHAIN]
    assert _chain(_policy(env, "client", t, PROFILE_CFG)) == [{"provider": "openai-codex", "model": "gpt-6.2-sol"}]


def test_override_outside_allow_list_refused(env):
    with pytest.raises(ValueError, match="not allowed"):
        _card(env, "client", fallback=["openrouter:x"])
    with pytest.raises(ValueError, match="not allowed"):
        _card(env, "claude-only", fallback=[CHAIN])


def test_withdrawn_allow_entry_drops_override_at_dispatch(env):
    t = _card(env, "client", fallback=[CHAIN])
    p = kb.board_metadata_path("client")
    meta = json.loads(p.read_text())
    meta["provider_policy"]["allow_fallback"] = []
    p.write_text(json.dumps(meta))
    assert _chain(_policy(env, "client", t, PROFILE_CFG)) is None


def test_gpt_primary_profile_runs_claude_on_policy_board(env):
    cfg = {"model": {"default": "gpt-6.2-sol", "provider": "openai-codex"}}
    policy = _policy(env, "client", _card(env, "client"), cfg)
    assert policy.provider == "claude-p" and policy.model == "claude-sonnet-5-5"
    assert policy.config()["model"]["default"] == "claude-sonnet-5-5"


def test_open_board_keeps_profile_chain_and_accepts_override(env):
    t = _card(env, "open")
    assert t.fallback_override is None
    t2 = _card(env, "open", fallback=["openrouter:x"])
    assert _chain(_policy(env, "open", t2, PROFILE_CFG)) == [{"provider": "openrouter", "model": "x"}]


def test_bad_spec_refused(env):
    with pytest.raises(ValueError, match="provider:model"):
        _card(env, "open", fallback=["nomodel"])


def test_set_model_provider_escapes_policy(env):
    t = _card(env, "client")
    with closing(connect(board="client")) as conn:
        kb.set_model_override(conn, t.id, "gpt-6.2-sol", "openai-codex")
        t = kb.get_task(conn, t.id)
    p = _policy(env, "client", t, PROFILE_CFG)
    assert (p.provider, p.model) == ("claude-p", "claude-sonnet-5-5")


def test_fenced_worker_cannot_name_other_board(env, monkeypatch):
    pin = kb.board_dir("open") / "kanban.db"
    monkeypatch.setenv("HERMES_KANBAN_DB", str(pin))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_x")
    with pytest.raises(ValueError, match="not the board this worker writes to"):
        kb.validate_card_fallback("client", [CHAIN])
    assert kb.validate_card_fallback("open", [CHAIN]) == [CHAIN]
