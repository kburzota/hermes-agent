"""Two lifecycle invariants, using real SQLite and a local GitHub HTTP contract."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli.kanban_db_connect import connect


@pytest.fixture
def github(tmp_path, monkeypatch):
    state: dict[str, Any] = {"conclusion": "success", "head": "a" * 40, "reads": 0, "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"].append(self.path)
            sha = state["head"]
            value: dict | list
            if self.path == state.get("unavailable_attribution"):
                self.send_error(403)
                return
            if self.path == "/graphql":
                value = {"data": {"repository": {"pullRequest": {
                    "headRefOid": sha, "baseRefName": "main", "state": "OPEN"}}}}
                if "branchProtectionRule" in self.headers.get("X-Test-Query", ""):
                    value["errors"] = [{"type": "FORBIDDEN", "message": "Resource not accessible by integration"}]
            elif self.path.endswith("/branches/main") and "/rules/" not in self.path:
                legacy = state.get("legacy", {"contexts": ["required"], "checks": [
                    {"context": "required", "app_id": 1}]})
                protection: dict[str, Any] = {"enabled": True}
                if legacy is not None:
                    protection["required_status_checks"] = legacy
                value = {"name": "main", "protected": True, "protection": protection}
            elif "/rules/branches/" in self.path:
                value = state.get("rules", [[]])
            elif "/check-runs" in self.path:
                run = {"id": 42, "name": "required", "head_sha": sha,
                       "app": {"id": 1, "slug": "builder"}, "status": "in_progress" if state["conclusion"] == "pending" else "completed", "conclusion": state["conclusion"],
                       "html_url": "https://github.com/acme/repo/actions/runs/42"}
                if state.get("stale"):
                    run["head_sha"] = "b" * 40
                runs = [] if state.get("missing") else [run]
                value = [{"total_count": 100 + len(runs), "check_runs": [
                    {**run, "id": 1000 + i, "name": "optional", "conclusion": "skipped"}
                    for i in range(100)]}, {"total_count": 100 + len(runs), "check_runs": runs}]
                if state.get("race"):
                    state["race"]()
                if state.get("head_change"):
                    state["head"] = "b" * 40
            elif "/statuses" in self.path:
                value = state.get("statuses", {}).get(self.path.split("/commits/")[1].split("/")[0], [[]])
            elif self.path == "/apps/builder":
                value = {"id": state.get("app_id", 1), "slug": "builder",
                         "html_url": "https://github.com/apps/builder"}
            elif self.path == "/users/builder%5Bbot%5D":
                value = {"id": state.get("bot_id", 954), "type": "Bot", "login": "builder[bot]",
                         "html_url": "https://github.com/apps/builder"}
            elif "/pulls/" in self.path:
                value = {"head": {"sha": sha}, "base": {"ref": "main"}, "state": "open"}
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    shim = tmp_path / "bin"
    shim.mkdir()
    gh = shim / "gh"
    gh.write_text(f"#!{sys.executable}\nimport sys,urllib.request\n"
                  f"u='http://127.0.0.1:{server.server_port}/'+sys.argv[2]\n"
                  "headers={'X-Test-Query':sys.argv[-1].replace(chr(10), ' ')} if sys.argv[2]=='graphql' else {}\n"
                  "try:\n"
                  "    print(urllib.request.urlopen(urllib.request.Request(u,headers=headers)).read().decode())\n"
                  "except urllib.error.HTTPError as exc:\n"
                  "    sys.exit(f'gh: {exc.reason} (HTTP {exc.code})')\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(shim) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    kb.init_db()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("legacy,rule_context,expected", [
    ({"contexts": ["required"], "checks": [{"context": "required", "app_id": 1}]}, None, "success"),
    ({"contexts": ["required"], "checks": [{"context": "required", "app_id": 2}]}, None, "missing"),
    ({"contexts": ["required"], "checks": [{"context": "required", "app_id": 1}]}, "another", "missing"),
    ({"contexts": [], "checks": []}, "required", "success"),
    ({"contexts": [], "checks": []}, None, "missing"),
    ({"contexts": ["required"], "checks": []}, "required", "infra"),
    ({"contexts": ["required"], "checks": [{"context": "required"}]}, "required", "infra"),
    (None, "required", "infra"),
])
def test_pr_acceptance_requires_complete_policy_without_admin_access(github, legacy, rule_context, expected):
    from hermes_cli.kanban_pr_acceptance import collect_acceptance

    github["legacy"] = legacy
    if rule_context:
        github["rules"] = [[{"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": rule_context, "integration_id": 1}]}}]]
    receipt = collect_acceptance("acme/repo", "https://github.com/acme/repo/pull/7")
    assert receipt["classification"] == expected
    assert receipt["head_sha"] == github["head"]
    assert receipt["ok"] is (expected == "success")
    if receipt["ok"]:
        assert receipt["required"] == [{"context": "required", "app_id": 1}]


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("case,expected", [
    ("correct app", "success"),
    ("wrong app", "missing"),
    ("wrong bot id", "missing"),
    ("missing creator", "missing"),
    ("non-bot creator", "missing"),
    ("non-canonical bot URL", "missing"),
    ("failure after success", "failure"),
    ("pending", "pending"),
    ("prior head", "missing"),
    ("head changed during collection", "stale"),
    ("check run with unattributed status", "success"),
    ("check run with unrelated status", "success"),
    ("check run with same-app failure", "failure"),
    ("check run with unavailable app", "infra"),
    ("check run with unavailable bot", "infra"),
])
def test_app_pinned_legacy_status_requires_exact_head_and_verified_source(github, case, expected):
    from hermes_cli.kanban_pr_acceptance import collect_acceptance

    creator = {"id": 954, "type": "Bot", "login": "builder[bot]",
               "html_url": "https://github.com/apps/builder"}
    status = {"id": 99, "context": "required", "state": "success", "creator": creator}
    github["missing"] = not case.startswith("check run with ")
    status_head = "c" * 40 if case == "prior head" else github["head"]
    github["statuses"] = {status_head: [[status]]}
    if case == "wrong app":
        github["app_id"] = 2
    elif case == "wrong bot id":
        github["bot_id"] = 955
    elif case in {"missing creator", "check run with unattributed status"}:
        status.pop("creator")
    elif case == "non-bot creator":
        creator["type"] = "User"
    elif case == "non-canonical bot URL":
        creator["html_url"] = "https://example.invalid/apps/builder"
    elif case in {"failure after success", "check run with same-app failure"}:
        github["statuses"][status_head].insert(0, [{**status, "id": 100, "state": "failure"}])
    elif case == "check run with unrelated status":
        creator.update(id=955, login="retired-builder[bot]", html_url="https://github.com/apps/retired-builder")
    elif case == "check run with unavailable app":
        github["unavailable_attribution"] = "/apps/builder"
    elif case == "check run with unavailable bot":
        github["unavailable_attribution"] = "/users/builder%5Bbot%5D"
    elif case == "pending":
        status["state"] = "pending"
    elif case == "head changed during collection":
        github["head_change"] = True

    receipt = collect_acceptance("https://github.com/acme/repo/pull/7", None)
    assert receipt["classification"] == expected
    assert receipt["ok"] is (expected == "success")
    if expected == "success":
        assert [(check["id"], check["head_sha"]) for check in receipt["checks"]] == [
            (99 if github["missing"] else 42, "a" * 40)]
    elif expected == "failure":
        assert [check["id"] for check in receipt["checks"]] == ([100] if github["missing"] else [42, 100])
    if case == "check run with unrelated status":
        assert "/apps/retired-builder" not in github["requests"]
    if expected == "infra":
        assert "could not verify legacy commit status attribution" in receipt["detail"].lower()


@pytest.mark.platforms("linux")
def test_pr_completion_requires_current_required_evidence(github):
    with connect() as conn:
        for conclusion in ("failure", "pending", "cancelled", "timed_out", "action_required", "neutral", "skipped", None, "success"):
            github.update(conclusion=conclusion, head="a" * 40)
            tid = kb.create_task(conn, title="Publish", completion_contract="acme/repo")
            ok = kb.complete_task(conn, tid, result="done", metadata={"published_pr": "https://github.com/acme/repo/pull/7"})
            assert ok is (conclusion == "success")
            task = kb.get_task(conn, tid)
            assert (task.status == "done") is ok
            receipts = [json.loads(r[0]) for r in conn.execute(
                "SELECT payload FROM task_events WHERE task_id=? AND kind='pr_acceptance'", (tid,))]
            assert receipts and receipts[-1]["head_sha"] == "a" * 40
            if not ok:
                assert task.status in {"running", "ready", "blocked", "review"}
                assert "retry" in receipts[-1]["recovery"]
                assert receipts[-1]["checks"][0]["id"] == 42
        for fault in ("missing", "stale", "head_change"):
            github.update(conclusion="success", head="a" * 40)
            github[fault] = True
            tid = kb.create_task(conn, title=fault, completion_contract="acme/repo")
            assert not kb.complete_task(conn, tid, result="done", metadata={"published_pr": "https://github.com/acme/repo/pull/7"})
            assert kb.get_task(conn, tid).status != "done"
            github.pop(fault)
        # Omission and a sibling repository cannot downgrade the stored declaration.
        tid = kb.create_task(conn, title="publish", completion_contract="acme/repo")
        assert not kb.complete_task(conn, tid, summary="local green")
        assert not kb.complete_task(conn, tid, result="done", metadata={"published_pr": "https://github.com/other/repo/pull/7"})
        before = len(github["requests"])
        local = kb.create_task(conn, title="local", completion_contract="local-only")
        assert kb.complete_task(conn, local, summary="https://github.com/acme/repo/pull/7 is background context")
        assert len(github["requests"]) == before


@pytest.mark.platforms("linux")
def test_acceptance_receipts_and_terminal_write_share_run_ownership(github):
    with connect() as conn:
        for conclusion in ("success", "failure"):
            tid = kb.create_task(conn, title="race", completion_contract="acme/repo")
            owner = kb.claim_task(conn, tid)
            run_id = owner.current_run_id
            def reclaim():
                with connect() as rival:
                    assert kb.block_task(rival, tid, reason="Reassigned during acceptance")
                    assert kb.unblock_task(rival, tid)
                    github["replacement"] = kb.claim_task(rival, tid).current_run_id
            github.update(conclusion=conclusion, race=reclaim)
            assert not kb.complete_task(conn, tid, result="done", expected_run_id=run_id,
                metadata={"published_pr": "https://github.com/acme/repo/pull/7"})
            assert kb.get_task(conn, tid).current_run_id == github["replacement"]
            assert github["replacement"] != run_id
            assert kb.get_task(conn, tid).status != "done"
            assert conn.execute("SELECT count(*) FROM task_events WHERE task_id=? AND kind='pr_acceptance'", (tid,)).fetchone()[0] == 0
            github.pop("race")


# --- #122689: acceptance must read the repo as the ASSIGNEE profile's gh login ---

@pytest.mark.platforms("posix")
def test_acceptance_runs_gh_as_the_assignee_profile(tmp_path, monkeypatch):
    """The gh child env carries the assignee's own GH credentials (its .env),
    never the ambient/launch residue, and an invisible repo is classified
    `auth` naming the repository — not a retryable `infra` failure."""
    from pathlib import Path

    launch_home = tmp_path / "home"
    launch_home.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(launch_home))
    assignee_home = launch_home / "profiles" / "b"
    assignee_home.mkdir(parents=True)
    (assignee_home / ".env").write_text("GH_TOKEN=b-token\n", encoding="utf-8")
    # Ambient residue that must NOT decide the login.
    monkeypatch.setenv("GH_TOKEN", "launch-token")
    monkeypatch.setenv("GH_CONFIG_DIR", "/nonexistent/launch/gh")

    env_dump = tmp_path / "gh_env.json"
    shim = tmp_path / "bin"
    shim.mkdir()
    gh = shim / "gh"
    gh.write_text(f"#!{sys.executable}\nimport json, os\n"
                  f"json.dump(dict(os.environ), open({str(env_dump)!r}, 'w'))\n"
                  "print(json.dumps({'data': {'repository': None}}))\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(shim) + os.pathsep + os.environ["PATH"])
    kb.init_db()
    with connect() as conn:
        tid = kb.create_task(conn, title="as-b", completion_contract="acme/repo", assignee="b")
        assert not kb.complete_task(conn, tid, result="done",
                                    metadata={"published_pr": "https://github.com/acme/repo/pull/7"})
        assert kb.get_task(conn, tid).status != "done"
        receipts = [json.loads(r[0]) for r in conn.execute(
            "SELECT payload FROM task_events WHERE task_id=? AND kind='pr_acceptance'", (tid,))]
        assert receipts[-1]["classification"] == "auth"
        assert "acme/repo" in receipts[-1]["detail"]
    captured = json.loads(env_dump.read_text())
    assert captured["GH_TOKEN"] == "b-token"
    assert captured.get("GH_CONFIG_DIR") != "/nonexistent/launch/gh"
    assert "credentials" in (kb.get_task(conn, tid).last_failure_error or "")


@pytest.mark.platforms("posix")
def test_assignee_without_own_gh_login_never_falls_through_to_ambient_login(tmp_path, monkeypatch):
    """An assignee profile with no GH_TOKEN/GH_CONFIG_DIR of its own must not inherit the
    launch user's ~/.config/gh (HOME/XDG_CONFIG_HOME stay the launch process's): gh is pinned
    to a profile-owned config dir, its 'not logged in' exit is classified `auth` naming the profile."""
    launch_home = tmp_path / "home"
    launch_home.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(launch_home))
    assignee_home = launch_home / "profiles" / "b"
    assignee_home.mkdir(parents=True)
    (assignee_home / ".env").write_text("", encoding="utf-8")
    monkeypatch.setenv("GH_TOKEN", "launch-token")
    monkeypatch.setenv("GH_CONFIG_DIR", "/nonexistent/launch/gh")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "launch-xdg"))

    env_dump = tmp_path / "gh_env.json"
    shim = tmp_path / "bin"
    shim.mkdir()
    gh = shim / "gh"
    # Real gh: GH_CONFIG_DIR wins; a config dir without hosts.yml means "not logged in" (exit 4).
    gh.write_text(f"#!{sys.executable}\nimport json, os, pathlib, sys\n"
                  f"pathlib.Path({str(env_dump)!r}).write_text(json.dumps(dict(os.environ)), encoding='utf-8')\n"
                  "if 'GH_CONFIG_DIR' in os.environ and not os.path.exists(os.environ['GH_CONFIG_DIR']):\n"
                  "    sys.exit(4)\n"
                  "print(json.dumps({'data': {'repository': None}}))\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(shim) + os.pathsep + os.environ["PATH"])
    kb.init_db()
    with connect() as conn:
        tid = kb.create_task(conn, title="as-b", completion_contract="acme/repo", assignee="b")
        assert not kb.complete_task(conn, tid, result="done",
                                    metadata={"published_pr": "https://github.com/acme/repo/pull/7"})
        receipt = json.loads(conn.execute(
            "SELECT payload FROM task_events WHERE task_id=? AND kind='pr_acceptance'", (tid,)).fetchone()[0])
    assert receipt["classification"] == "auth"
    assert "'b'" in receipt["detail"] and "no login" in receipt["detail"]
    captured = json.loads(env_dump.read_text(encoding="utf-8-sig"))
    assert captured["GH_CONFIG_DIR"] == str(assignee_home / "gh")
    assert "GH_TOKEN" not in captured and "GITHUB_TOKEN" not in captured


def test_assigned_card_with_unresolvable_profile_is_auth_not_ambient(tmp_path, monkeypatch):
    """A card assigned to a profile that no longer exists must not run gh as the completing
    process's ambient login: classification `auth` naming the profile, gh never invoked."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))  # any gh spawn would fail as infra
    kb.init_db()
    with connect() as conn:
        tid = kb.create_task(conn, title="as-ghost", completion_contract="acme/repo", assignee="ghost")
        assert not kb.complete_task(conn, tid, result="done",
                                    metadata={"published_pr": "https://github.com/acme/repo/pull/7"})
        receipt = json.loads(conn.execute(
            "SELECT payload FROM task_events WHERE task_id=? AND kind='pr_acceptance'", (tid,)).fetchone()[0])
    assert receipt["classification"] == "auth"
    assert "'ghost'" in receipt["detail"] and "cannot be resolved" in receipt["detail"]
