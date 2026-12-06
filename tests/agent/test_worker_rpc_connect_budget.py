"""A managed worker's dial to a busy owner must outlast a multi-second loop stall.

Dec 6 14:39: the gateway's loop stalled ~30 s; four workers' 5 s websocket handshakes timed out
("owner_unavailable"), so each exited before ``worker_bound`` and its card sat running.
"""
import pytest

from agent import runtime_session_store as store


def test_every_owner_dial_step_gets_the_connect_budget(monkeypatch, tmp_path):
    seen = {}
    import hermes_cli.gateway_runtime as gr
    import hermes_cli.gateway_runtime_discovery as disc
    from websockets.sync import client

    class Stop(Exception):
        pass

    def discover(home, timeout):
        seen['discover'] = timeout
        return type('D', (), {'endpoint': 'e', 'state': 'ready', 'reason_code': None})()

    def identify(home, timeout):
        seen['identify'] = timeout
        return {'pid': -1}

    def connect(url, **kw):
        seen['open'] = kw['open_timeout']
        raise Stop

    monkeypatch.setattr(gr, 'discover_gateway_endpoint', discover)
    monkeypatch.setattr(disc, 'query_identify', identify)
    monkeypatch.setattr(gr, 'control_home_for', lambda home, endpoint: home)
    monkeypatch.setattr('hermes_cli.gateway_client._session_ticket', lambda *a, **k: 't')
    monkeypatch.setattr('hermes_cli.gateway_client.gateway_ws_target', lambda *a, **k: ('ws://x', None))
    monkeypatch.setattr(client, 'connect', connect)
    with pytest.raises(Stop):
        store.WorkerRPC(tmp_path)._connection()
    assert seen == {'discover': 30, 'identify': 30, 'open': 30}
    assert store.OWNER_CONNECT_TIMEOUT == 30
