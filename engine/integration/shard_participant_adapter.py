"""P3 adapter from the agreed durable shard participant API to 2PC.

P2's participant must implement begin/stage/prepare/commit/abort/status.
"""
from __future__ import annotations


class ShardParticipantAdapter:
    def __init__(self, shard, participant_id: str | None = None):
        required = ("begin", "stage", "prepare", "commit", "abort", "get_transaction_status")
        missing = [name for name in required if not callable(getattr(shard, name, None))]
        if missing:
            raise TypeError(f"shard is missing durable participant methods: {missing}")
        self.shard = shard
        self.participant_id = participant_id or getattr(shard, "participant_id", None)
        if not self.participant_id:
            raise ValueError("participant_id is required")

    def begin(self, txid: str) -> None:
        self.shard.begin(txid)

    def stage(self, txid: str, command: tuple) -> None:
        self.shard.stage(txid, command)

    def prepare(self, txid: str) -> bool:
        return bool(self.shard.prepare(txid))

    def commit(self, txid: str) -> None:
        self.shard.commit(txid)

    def abort(self, txid: str) -> None:
        self.shard.abort(txid)

    def get_transaction_status(self, txid: str) -> str:
        return self.shard.get_transaction_status(txid)
