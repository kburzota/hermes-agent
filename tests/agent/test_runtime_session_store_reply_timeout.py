"""A worker waits out any owner stall the owner itself survives (20 s crashed fleet workers under load)."""
from types import SimpleNamespace


def test_worker_rpc_waits_for_a_slow_owner_reply(tmp_path):
    from agent import runtime_session_store as store

    waits = []

    class Link:
        ws = SimpleNamespace(close=lambda: None)

        def send(self, request_id, message):
            self.id = request_id

        def receive(self, timeout):
            waits.append(timeout)
            return {'id': self.id, 'result': {'ok': True}}

    rpc = store.WorkerRPC(tmp_path)
    rpc._connection = lambda: Link()
    assert rpc('worker.persist') == {'ok': True}
    assert waits == [store.OWNER_REPLY_TIMEOUT]


def test_reply_budget_outlasts_the_owner_loop_watchdog():
    """The owner restarts only after max_strikes missed probes, each up to interval + timeout late."""
    from agent.runtime_session_store import OWNER_REPLY_TIMEOUT
    from gateway import shutdown_watchdog as wd

    window = wd.DEFAULT_LOOP_WATCHDOG_MAX_STRIKES * (
        wd.DEFAULT_LOOP_WATCHDOG_INTERVAL_S + wd.DEFAULT_LOOP_WATCHDOG_TIMEOUT_S)
    assert OWNER_REPLY_TIMEOUT > window


def test_worker_survives_a_30s_owner_stall(tmp_path):
    """Regression (pr-chain#530): the owner stalls 30 s under Mac load; a 20 s wait killed the worker."""
    from agent import runtime_session_store as store

    stall = 30

    class StalledOwner:
        ws = SimpleNamespace(close=lambda: None)

        def send(self, request_id, message):
            self.id = request_id

        def receive(self, timeout):  # same contract as the real link: give up after `timeout`, else reply
            if timeout < stall:
                raise TimeoutError('worker_receipt_timeout')
            return {'id': self.id, 'result': {'ok': True}}

    rpc = store.WorkerRPC(tmp_path)
    rpc._connection = lambda: StalledOwner()
    assert rpc('worker.persist') == {'ok': True}
