"""Every owner dial (viewer, worker RPC, A2A forward, bot delivery, Ink bootstrap) builds the same target."""
from types import SimpleNamespace

from hermes_cli.gateway_client import GATEWAY_WS_PROTOCOL, gateway_ws_target


def test_gateway_ws_target_maps_scheme_and_carries_one_ticket_protocol():
    assert gateway_ws_target(SimpleNamespace(api_origin='http://127.0.0.1:9'), 't1') == (
        'ws://127.0.0.1:9/api/ws', [GATEWAY_WS_PROTOCOL, 'hermes-gateway-ticket.t1'])
    url, protocols = gateway_ws_target(SimpleNamespace(api_origin='https://owner.local'), 't2')
    assert url == 'wss://owner.local/api/ws' and protocols[0] == 'hermes-gateway-v1'


def test_keepalive_pings_only_for_an_explicit_remote_url(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from hermes_cli import gateway_client as gc

    seen = {}

    class _Ws:
        subprotocol = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class _Client:
        def __init__(self, ws):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    def fake_connect(url, **kw):
        seen['ping'] = kw['ping_interval']
        return _Ws()

    monkeypatch.setattr('websockets.asyncio.client.connect', fake_connect)
    monkeypatch.setattr(gc, 'GatewayClient', _Client)
    monkeypatch.setenv('HERMES_TUI_GATEWAY_URL', 'wss://remote.example/api/ws')

    async def run():
        async with gc.connect_gateway():
            pass

    asyncio.run(run())
    assert seen['ping'] == 20
