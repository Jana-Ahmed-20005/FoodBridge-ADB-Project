import json

from engine.integration.embedding_outbox import EmbeddingOutbox
from engine.integration.record_change_hooks import EmbeddingSourceConfig, RecordChangeHooks


class FakePipeline:
    def __init__(self): self.calls = []
    def upsert(self, sid, text, metadata): self.calls.append(("UPSERT", sid, text, metadata))
    def delete(self, sid): self.calls.append(("DELETE", sid))


def test_outbox_reopens_and_drains(tmp_path):
    path = tmp_path / "embedding-outbox.json"
    outbox = EmbeddingOutbox(path)
    event_id = outbox.enqueue("UPSERT", 7, text="surplus bread", metadata={"region": "north"})
    reopened = EmbeddingOutbox(path)
    pipeline = FakePipeline()
    result = reopened.drain(pipeline)
    assert result == {"completed": [event_id], "failed": []}
    assert pipeline.calls == [("UPSERT", "7", "surplus bread", {"region": "north"})]
    assert reopened.pending() == []


def test_failed_event_remains_pending(tmp_path):
    outbox = EmbeddingOutbox(tmp_path / "outbox.json")
    event_id = outbox.enqueue("UPSERT", "x", text="description")
    class Broken:
        def upsert(self, *args): raise RuntimeError("offline")
        def delete(self, *args): raise RuntimeError("offline")
    result = outbox.drain(Broken())
    assert result["failed"] == [event_id]
    assert outbox.pending()[0]["status"] == "PENDING"


def test_record_hooks_only_enqueue_configured_sources(tmp_path):
    outbox = EmbeddingOutbox(tmp_path / "outbox.json")
    hooks = RecordChangeHooks(outbox, {
        "Donations": EmbeddingSourceConfig("donation_id", "description", ("region_id",))
    })
    assert hooks.after_insert("Other", {"id": 1}) is None
    hooks.after_insert("Donations", {"donation_id": 1, "description": "bread", "region_id": "N"})
    assert hooks.after_update("Donations", {"donation_id": 1, "description": "bread"},
                              {"donation_id": 1, "description": "rice"})
    hooks.after_delete("Donations", {"donation_id": 1})
    assert [e["operation"] for e in outbox.pending()] == ["UPSERT", "UPSERT", "DELETE"]
