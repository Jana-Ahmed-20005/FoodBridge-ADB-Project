from engine.integration.shard_participant_adapter import ShardParticipantAdapter


class FakeShard:
    participant_id = "north"
    def __init__(self): self.calls = []
    def begin(self, txid): self.calls.append(("begin", txid))
    def stage(self, txid, command): self.calls.append(("stage", txid, command))
    def prepare(self, txid): self.calls.append(("prepare", txid)); return True
    def commit(self, txid): self.calls.append(("commit", txid))
    def abort(self, txid): self.calls.append(("abort", txid))
    def get_transaction_status(self, txid): return "PREPARED"


def test_adapter_delegates_exactly():
    shard = FakeShard()
    adapter = ShardParticipantAdapter(shard)
    adapter.begin("t1")
    adapter.stage("t1", ("insert", "Donations", {"id": 1}))
    assert adapter.prepare("t1") is True
    adapter.commit("t1")
    assert adapter.get_transaction_status("t1") == "PREPARED"
    assert [x[0] for x in shard.calls] == ["begin", "stage", "prepare", "commit"]


def test_adapter_rejects_incomplete_shard():
    class Bad: participant_id = "bad"
    try:
        ShardParticipantAdapter(Bad())
    except TypeError as exc:
        assert "durable participant methods" in str(exc)
    else:
        raise AssertionError("expected TypeError")
