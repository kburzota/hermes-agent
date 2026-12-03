"""A worker waits long enough for a loaded owner to reply (20 s crashed fleet workers at load 300+)."""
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
    assert waits == [store.OWNER_REPLY_TIMEOUT] and waits[0] >= 90

