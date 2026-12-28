"""A fire that meets a starting gateway waits for it instead of booking a failed run (agent-kit#163)."""
import contextlib

import pytest

from cron import scheduler_authority as SA
from hermes_cli.gateway_client import GatewayUnavailableError


class _Client:
    async def rpc(self, op, **data):
        if op == 'cron.submit':
            return {'session_id': 's', 'admission_id': 'a'}
        return {'status': 'terminal', 'result': [True, 'out', 'resp', None]}


def _run(monkeypatch, tmp_path, states, retry_s=120.0):
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    calls, sleeps = [], []

    @contextlib.asynccontextmanager
    async def connect():
        calls.append(1)
        if states:
            raise GatewayUnavailableError('Gateway starting: deadline', states.pop(0))
        yield _Client()

    async def fake_sleep(delay):
        sleeps.append(delay)

    import hermes_cli.gateway_client as GC
    monkeypatch.setattr(GC, 'connect_gateway', connect)
    monkeypatch.setattr(SA.asyncio, 'sleep', fake_sleep)
    monkeypatch.setattr(SA, 'GATEWAY_START_RETRY_S', retry_s)
    monkeypatch.setattr('gateway.session_cron.owner_for_home', lambda home: None)
    job = {'id': 'j1', 'execution_id': 'e1'}
    return SA.run_canonical_job(job), calls, sleeps


def test_starting_gateway_is_retried_until_ready(monkeypatch, tmp_path):
    result, calls, sleeps = _run(monkeypatch, tmp_path, ['starting', 'starting', 'draining'])
    assert len(calls) == 4 and sleeps == [2.0, 4.0, 8.0]
    assert result[0] is True


@pytest.mark.parametrize('states,retry_s', [(['starting'] * 50, 10.0), (['runtime_exited'], 120.0)])
def test_unavailable_beyond_deadline_or_other_state_fails_the_fire(monkeypatch, tmp_path, states, retry_s):
    result, calls, _ = _run(monkeypatch, tmp_path, states, retry_s)
    assert result[0] is False and 'GatewayUnavailableError' in result[3]
    assert len(calls) < 6
