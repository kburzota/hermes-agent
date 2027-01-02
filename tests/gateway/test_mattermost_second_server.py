"""A profile on two Mattermost servers: ``mattermost`` (MATTERMOST_*) and ``mattermost_2`` (MATTERMOST_2_*).

Contract:
S1 An inbound post on each server is answered on that same server (its URL, its token), never the other.
S2 The allow-list is per server: a user allow-listed on server 1 gets nothing on server 2.
S3 Sessions never collide across servers: the key carries the platform.
S4 Env: both servers load side by side; single-server env loads exactly as before (no mattermost_2).
S5 Out-of-process cron send for server 2 uses MATTERMOST_2_* env, never the first server's.
"""
import json

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.run import GatewayRunner
from gateway.session import build_session_key
from gateway.session_authority import initialize_session_authority
from gateway.session_results import execution_result
from tests.waiting import async_wait_until

KYLE_1, CALI_2 = "kyle_on_server_one", "cali_on_server_two"


async def _fake_server():
    """A Mattermost stand-in recording every POST /api/v4/posts as (Authorization, body)."""
    posts = []

    async def create_post(request):
        posts.append((request.headers.get("Authorization"), await request.json()))
        return web.json_response({"id": f"reply{len(posts)}"})

    app = web.Application()
    app.router.add_post("/api/v4/posts", create_post)
    server = TestServer(app)
    await server.start_server()
    return server, posts


def _event(post_id, user, channel):
    post = {"id": post_id, "user_id": user, "channel_id": channel, "message": "hello", "create_at": 1}
    return {"event": "posted", "data": {"post": json.dumps(post), "channel_type": "D", "sender_name": "@x"}}


@pytest.mark.asyncio
async def test_two_servers_reply_on_their_own_server_and_enforce_their_own_allowlist(tmp_path, monkeypatch):
    """Contract: S1, S2, S3"""
    from plugins.platforms.mattermost.adapter import MattermostAdapter, MattermostSecondAdapter
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("MATTERMOST_ALLOWED_USERS", KYLE_1)
    monkeypatch.setenv("MATTERMOST_2_ALLOWED_USERS", CALI_2)
    (s1, posts1), (s2, posts2) = await _fake_server(), await _fake_server()
    a1 = MattermostAdapter(PlatformConfig(enabled=True, token="tok-one", extra={"url": str(s1.make_url(""))}))
    a2 = MattermostSecondAdapter(PlatformConfig(enabled=True, token="tok-two", extra={"url": str(s2.make_url(""))}))
    assert (a1.platform, a2.platform) == (Platform.MATTERMOST, Platform.MATTERMOST_2)
    runner = GatewayRunner(GatewayConfig(sessions_dir=tmp_path / "sessions"))
    runner.adapters = {Platform.MATTERMOST: a1, Platform.MATTERMOST_2: a2}
    authority = await initialize_session_authority(runner, profile_id="default", instance_id="mm2")
    turns = []

    async def turn(event, *_args, **_kwargs):
        turns.append((event.source.platform, event.source.user_id))
        execution_result.get()["result"] = {"final_response": f"ok {event.source.platform.value}", "messages": []}
        return f"ok {event.source.platform.value}"

    monkeypatch.setattr(runner, "_handle_message_with_agent", turn)
    for adapter, bot in ((a1, "bot1"), (a2, "bot2")):
        adapter._bot_user_id, adapter._bot_username = bot, bot
        adapter.gateway_runner = runner
        adapter._session = aiohttp.ClientSession()
        runner._wire_adapter_handlers(adapter)
    try:
        await a1._handle_ws_event(_event("p1", KYLE_1, "dm_one"))
        await async_wait_until(lambda: posts1, timeout=20, what="reply on server 1")
        # Kyle is allow-listed on server 1 only: his post on server 2 must get no turn and no reply.
        await a2._handle_ws_event(_event("p2", KYLE_1, "dm_two_kyle"))
        await a2._handle_ws_event(_event("p3", CALI_2, "dm_two"))
        await async_wait_until(lambda: posts2, timeout=20, what="reply on server 2")
        assert turns == [(Platform.MATTERMOST, KYLE_1), (Platform.MATTERMOST_2, CALI_2)], turns
        assert [(auth, body["channel_id"], body["message"]) for auth, body in posts1] == [
            ("Bearer tok-one", "dm_one", "ok mattermost")]
        assert [(auth, body["channel_id"], body["message"]) for auth, body in posts2] == [
            ("Bearer tok-two", "dm_two", "ok mattermost_2")]
    finally:
        for adapter in (a1, a2):
            await adapter._session.close()
        await s1.close()
        await s2.close()
        authority.db.close()

    same_chat = dict(chat_id="same_channel", chat_type="dm", user_id="u")
    key1 = build_session_key(a1.build_source(**same_chat))
    key2 = build_session_key(a2.build_source(**same_chat))
    assert key1 != key2 and ":mattermost_2:" in key2 and ":mattermost:" in key1


def _load_env_config():
    from gateway.config import _apply_env_overrides
    config = GatewayConfig()
    _apply_env_overrides(config)
    return config


def test_env_loads_both_servers_and_single_server_is_unchanged(monkeypatch):
    """Contract: S4"""
    monkeypatch.setenv("MATTERMOST_URL", "https://chat.one.example")
    monkeypatch.setenv("MATTERMOST_TOKEN", "tok-one")
    monkeypatch.setenv("MATTERMOST_HOME_CHANNEL", "home_one")
    single = _load_env_config()
    assert Platform.MATTERMOST_2 not in single.platforms
    assert single.platforms[Platform.MATTERMOST].extra["url"] == "https://chat.one.example"
    assert single.platforms[Platform.MATTERMOST].token == "tok-one"

    monkeypatch.setenv("MATTERMOST_2_URL", "https://chat.two.example")
    monkeypatch.setenv("MATTERMOST_2_TOKEN", "tok-two")
    monkeypatch.setenv("MATTERMOST_2_HOME_CHANNEL", "home_two")
    both = _load_env_config()
    one, two = both.platforms[Platform.MATTERMOST], both.platforms[Platform.MATTERMOST_2]
    assert (one.extra["url"], one.token, both.get_home_channel(Platform.MATTERMOST).chat_id) == (
        "https://chat.one.example", "tok-one", "home_one")
    assert (two.extra["url"], two.token, both.get_home_channel(Platform.MATTERMOST_2).chat_id) == (
        "https://chat.two.example", "tok-two", "home_two")


def test_second_server_reads_only_its_own_env(monkeypatch):
    """Contract: S2, S4 (reply mode and channel gating come from MATTERMOST_2_*)"""
    from plugins.platforms.mattermost.adapter import MattermostSecondAdapter
    monkeypatch.setenv("MATTERMOST_REPLY_MODE", "thread")
    monkeypatch.setenv("MATTERMOST_FREE_RESPONSE_CHANNELS", "free_one")
    monkeypatch.setenv("MATTERMOST_2_FREE_RESPONSE_CHANNELS", "free_two")
    a2 = MattermostSecondAdapter(PlatformConfig(enabled=True, token="t", extra={"url": "https://two.example"}))
    a2._bot_user_id, a2._bot_username = "bot2", "bot2"
    assert a2._reply_mode == "off"
    assert a2._apply_channel_gating("free_two", "hi") == "hi"
    assert a2._apply_channel_gating("free_one", "hi") is None


def test_second_platform_is_registered_with_its_own_allowlist_env():
    """Contract: S2"""
    from gateway.platform_env import authz_field
    from plugins.platforms.mattermost.adapter import register

    class Ctx:
        entries = {}

        def register_platform(self, name, **kwargs):
            self.entries[name] = kwargs

    ctx = Ctx()
    register(ctx)
    assert ctx.entries["mattermost"]["allowed_users_env"] == "MATTERMOST_ALLOWED_USERS"
    assert ctx.entries["mattermost_2"]["allowed_users_env"] == "MATTERMOST_2_ALLOWED_USERS"
    assert ctx.entries["mattermost_2"]["cron_deliver_env_var"] == "MATTERMOST_2_HOME_CHANNEL"
    # Core's no-plugin fallback (safe mode, plugin disabled) gates on the same names.
    assert authz_field("mattermost_2", "allowed_users_env") == "MATTERMOST_2_ALLOWED_USERS"


@pytest.mark.asyncio
async def test_standalone_cron_send_for_second_server_uses_its_own_env(monkeypatch):
    """Contract: S5"""
    from plugins.platforms.mattermost.adapter import _standalone_send_second
    (s1, posts1), (s2, posts2) = await _fake_server(), await _fake_server()
    try:
        monkeypatch.setenv("MATTERMOST_URL", str(s1.make_url("")))
        monkeypatch.setenv("MATTERMOST_TOKEN", "tok-one")
        monkeypatch.setenv("MATTERMOST_2_URL", str(s2.make_url("")))
        monkeypatch.setenv("MATTERMOST_2_TOKEN", "tok-two")
        result = await _standalone_send_second(PlatformConfig(), "home_two", "cron report")
        assert result["success"] and result["platform"] == "mattermost_2", result
        assert posts1 == [] and posts2 == [("Bearer tok-two", {"channel_id": "home_two", "message": "cron report"})]
    finally:
        await s1.close()
        await s2.close()
