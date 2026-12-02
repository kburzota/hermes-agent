"""Long replies keep their thread through a 429 or a stale root (Mattermost adapter)."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.gateway.test_mattermost import _make_adapter


def _resp(status, body=None, headers=None, text=""):
    r = AsyncMock()
    r.status = status
    r.headers = headers or {}
    r.json = AsyncMock(return_value=body or {})
    r.text = AsyncMock(return_value=text)
    r.__aenter__ = AsyncMock(return_value=r)
    r.__aexit__ = AsyncMock(return_value=False)
    return r


@pytest.fixture(autouse=True)
def _no_sleep():
    with patch("plugins.platforms.mattermost.adapter.asyncio.sleep", new=AsyncMock()) as s:
        yield s


@pytest.mark.asyncio
async def test_multi_chunk_reply_to_thread_reply_survives_429_on_get():
    a = _make_adapter()
    a._session = MagicMock()
    a._reply_mode = "thread"
    # reply_to is a reply (root_id=true_root); the first GET is rate limited.
    a._session.get = MagicMock(side_effect=[_resp(429, headers={"Retry-After": "2"}),
                                            _resp(200, {"id": "reply1", "root_id": "true_root"})])
    a._session.post = MagicMock(side_effect=lambda *_, **__: _resp(200, {"id": "p"}))
    result = await a.send("ch", "word " * 2500, reply_to="reply1")  # > 2 chunks
    assert result.success
    posts = a._session.post.call_args_list
    assert len(posts) >= 2
    assert {c[1]["json"]["root_id"] for c in posts} == {"true_root"}
    assert a._session.get.call_count == 2  # one resolve (plus the retry), not one per chunk


@pytest.mark.asyncio
async def test_metadata_thread_id_used_without_a_lookup():
    a = _make_adapter()
    a._session = MagicMock()
    a._reply_mode = "thread"
    a._session.get = MagicMock()
    a._session.post = MagicMock(return_value=_resp(200, {"id": "p"}))
    await a.send("ch", "hi", reply_to="reply1", metadata={"thread_id": "true_root"})
    a._session.get.assert_not_called()
    assert a._session.post.call_args[1]["json"]["root_id"] == "true_root"


@pytest.mark.asyncio
async def test_invalid_root_id_re_resolves_and_retries_threaded():
    a = _make_adapter()
    a._session = MagicMock()
    a._reply_mode = "thread"
    bad = _resp(400, text="api.context.invalid_param.app_error: invalid root_id")
    a._session.post = MagicMock(side_effect=[bad, _resp(200, {"id": "p"})])
    a._session.get = MagicMock(return_value=_resp(200, {"id": "reply1", "root_id": "true_root"}))
    result = await a.send("ch", "hi", metadata={"thread_id": "reply1", "notify": True})
    assert result.success
    sent = [c[1]["json"] for c in a._session.post.call_args_list]
    assert [p["root_id"] for p in sent] == ["reply1", "true_root"]
    assert "Mattermost thread delivery failed" not in sent[1]["message"]
