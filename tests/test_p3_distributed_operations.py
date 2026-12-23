from engine.integration.distributed_operations import DistributedOperations
from engine.integration.shard_participant_adapter import ShardParticipantAdapter


class Shard:
    def __init__(self, pid): self.participant_id = pid; self.calls = []
    def begin(self, txid): self.calls.append(("begin", txid))
    def stage(self, txid, command): self.calls.append(("stage", txid, command))
    def prepare(self, txid): self.calls.append(("prepare", txid)); return True
    def commit(self, txid): self.calls.append(("commit", txid))
    def abort(self, txid): self.calls.append(("abort", txid))
    def get_transaction_status(self, txid): return "COMMITTED"


def test_distributed_operations_stages_then_commits(tmp_path):
    north, south = Shard("north"), Shard("south")
    service = DistributedOperations(
        [ShardParticipantAdapter(north), ShardParticipantAdapter(south)],
        str(tmp_path / "2pc.jsonl"),
    )
    result = service.execute("transfer-1", {
        "north": [("decrement", "Inventory", {"sku": "A", "qty": 2})],
        "south": [("increment", "Inventory", {"sku": "A", "qty": 2})],
    })
    assert result.committed is True
    assert [call[0] for call in north.calls] == ["begin", "stage", "prepare", "commit"]
    assert [call[0] for call in south.calls] == ["begin", "stage", "prepare", "commit"]


def test_distributed_operations_rejects_unknown_participant(tmp_path):
    shard = Shard("north")
    service = DistributedOperations([ShardParticipantAdapter(shard)], str(tmp_path / "2pc.jsonl"))
    try:
        service.execute("bad", {"missing": []})
    except KeyError as exc:
        assert "unknown participants" in str(exc)
    else:
        raise AssertionError("expected KeyError")
