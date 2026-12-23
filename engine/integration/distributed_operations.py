"""P3 staged cross-shard transaction facade over durable 2PC participants."""
from __future__ import annotations

from engine.transactions.two_phase_commit import DurableDistributedTransactionCoordinator


class DistributedOperations:
    def __init__(self, participants, journal_path: str):
        self.participants = tuple(participants)
        self.coordinator = DurableDistributedTransactionCoordinator(self.participants, journal_path)

    def execute(self, txid: str, commands_by_participant: dict[str, list[tuple]]):
        known = {p.participant_id: p for p in self.participants}
        unknown = set(commands_by_participant) - set(known)
        if unknown:
            raise KeyError(f"unknown participants: {sorted(unknown)}")
        begun = []
        try:
            # Every coordinator participant is begun, including participants
            # with no commands, so the coordinator's participant set and the
            # durable BEGIN record are identical.
            for participant in self.participants:
                participant.begin(txid)
                begun.append(participant)
                for command in commands_by_participant.get(participant.participant_id, []):
                    participant.stage(txid, command)
        except Exception:
            for participant in begun:
                try: participant.abort(txid)
                except Exception: pass
            raise
        # The coordinator persists its decision before asking participants to commit.
        return self.coordinator.execute(txid)

    def recover(self):
        return self.coordinator.recover_in_doubt()
