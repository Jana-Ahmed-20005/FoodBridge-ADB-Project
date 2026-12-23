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


class DurableDistributedTransactionCoordinator(DistributedTransactionCoordinator):
    """2PC coordinator with an fsync'd decision journal.

    Participants must implement the existing prepare/commit/abort protocol.
    The journal makes coordinator decisions recoverable; it does not turn a
    non-2PC shard into a participant or provide participant-side durability.
    """
    def __init__(self, participants: Sequence[Participant], journal_path):
        import json
        import os
        super().__init__(participants)
        self.journal_path = os.fspath(journal_path)
        os.makedirs(os.path.dirname(os.path.abspath(self.journal_path)), exist_ok=True)
        self._json = json

    def _append(self, event: dict) -> None:
        import os
        raw = self._json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n"
        with open(self.journal_path, "a", encoding="utf-8") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())

    def _history(self) -> dict[str, dict]:
        import os
        history = {}
        if not os.path.exists(self.journal_path):
            return history
        with open(self.journal_path, "r", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                event = self._json.loads(line)
                state = history.setdefault(event["txid"], {"decision": None, "participants": set()})
                if event["event"] in ("COMMIT_DECISION", "ABORT_DECISION"):
                    state["decision"] = event["event"]
                elif event["event"] == "PARTICIPANT_DONE":
                    state["participants"].add(event["participant_id"])
                elif event["event"] == "DONE":
                    state["done"] = True
        return history

    def execute(self, txid: str) -> TwoPCResult:
        if not txid:
            raise ValueError("txid must not be empty")
        if txid in self._history():
            raise ValueError(f"transaction {txid!r} already exists in coordinator journal")
        prepared = []
        failed = []
        self._append({"event": "BEGIN", "txid": txid,
                      "participants": [p.participant_id for p in self.participants]})
        for participant in self.participants:
            try:
                if participant.prepare(txid):
                    prepared.append(participant)
                    self._append({"event": "PREPARED", "txid": txid,
                                  "participant_id": participant.participant_id})
                else:
                    failed.append(participant.participant_id)
                    break
            except Exception:
                failed.append(participant.participant_id)
                break
        if failed:
            self._append({"event": "ABORT_DECISION", "txid": txid})
            abort_failed = False
            for participant in prepared:
                try:
                    participant.abort(txid)
                    self._append({"event": "PARTICIPANT_DONE", "txid": txid,
                                  "participant_id": participant.participant_id})
                except Exception:
                    abort_failed = True
                    failed.append(participant.participant_id)
            if not abort_failed:
                self._append({"event": "DONE", "txid": txid})
            return TwoPCResult(txid, False, tuple(p.participant_id for p in prepared), tuple(failed))

        # The durable decision is recorded before any participant commit call.
        self._append({"event": "COMMIT_DECISION", "txid": txid})
        committed, failed = [], []
        for participant in prepared:
            try:
                participant.commit(txid)
                committed.append(participant.participant_id)
                self._append({"event": "PARTICIPANT_DONE", "txid": txid,
                              "participant_id": participant.participant_id})
            except Exception:
                failed.append(participant.participant_id)
        if not failed:
            self._append({"event": "DONE", "txid": txid})
        return TwoPCResult(txid, not failed, tuple(committed), tuple(failed))

    def recover_in_doubt(self) -> dict[str, list[str]]:
        """Retry durable decisions; caller must supply the same participants."""
        participants = {p.participant_id: p for p in self.participants}
        completed = []
        unresolved = []
        for txid, state in self._history().items():
            if state.get("done") or state["decision"] is None:
                continue
            # A COMMIT decision applies to every participant that voted PREPARED.
            # PREPARED records are recovered from the journal in a second pass.
            prepared_ids = []
            with open(self.journal_path, "r", encoding="utf-8") as stream:
                for line in stream:
                    event = self._json.loads(line)
                    if event.get("txid") == txid and event.get("event") == "PREPARED":
                        prepared_ids.append(event["participant_id"])
            for pid in prepared_ids:
                if pid in state["participants"]:
                    continue
                participant = participants.get(pid)
                if participant is None:
                    unresolved.append(f"{txid}:{pid}")
                    continue
                try:
                    if state["decision"] == "COMMIT_DECISION":
                        participant.commit(txid)
                    else:
                        participant.abort(txid)
                    self._append({"event": "PARTICIPANT_DONE", "txid": txid,
                                  "participant_id": pid})
                    completed.append(f"{txid}:{pid}")
                except Exception:
                    unresolved.append(f"{txid}:{pid}")
            if not any(item.startswith(txid + ":") for item in unresolved):
                self._append({"event": "DONE", "txid": txid})
        return {"completed": completed, "unresolved": unresolved}
