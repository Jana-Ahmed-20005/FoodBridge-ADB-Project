"""P3 M5 initial 2PC coordinator over transport-independent participants."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Protocol, Sequence


class Participant(Protocol):
    participant_id: str
    def prepare(self, txid: str) -> bool: ...
    def commit(self, txid: str) -> None: ...
    def abort(self, txid: str) -> None: ...


@dataclass(frozen=True)
class TwoPCResult:
    txid: str
    committed: bool
    prepared: tuple[str, ...]
    failed: tuple[str, ...]


class DistributedTransactionCoordinator:
    """Basic 2PC control flow; durable coordinator logging is not yet wired."""
    def __init__(self, participants: Sequence[Participant]):
        self.participants = tuple(participants)
        ids = [p.participant_id for p in self.participants]
        if len(ids) != len(set(ids)):
            raise ValueError("participant_id values must be unique")

    def execute(self, txid: str) -> TwoPCResult:
        prepared = []
        failed = []
        for participant in self.participants:
            try:
                if participant.prepare(txid):
                    prepared.append(participant)
                else:
                    failed.append(participant.participant_id)
                    break
            except Exception:
                failed.append(participant.participant_id)
                break
        if failed:
            for participant in prepared:
                try: participant.abort(txid)
                except Exception: pass
            return TwoPCResult(txid, False, tuple(p.participant_id for p in prepared), tuple(failed))
        committed = []
        for participant in prepared:
            try:
                participant.commit(txid)
                committed.append(participant.participant_id)
            except Exception:
                # 2PC cannot safely roll back participants already committed.
                # Caller must retry/recover this in-doubt transaction.
                failed.append(participant.participant_id)
        return TwoPCResult(txid, not failed, tuple(committed), tuple(failed))
