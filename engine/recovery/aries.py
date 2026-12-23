"""ARIES-style analysis/redo/undo for full-page before/after images.

The recovery manager is storage-API agnostic. fetch_page(file_id, page_id)
returns a Page-like object with .page_lsn; write_page(file_id, page_id,
image, lsn) persists a complete PAGE_SIZE image and stamps its page LSN. This keeps WAL independent from
BufferPool ownership and makes crash-injection tests deterministic.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from .log_record import LogRecord, LogType

@dataclass
class TransactionState:
    txid: int
    last_lsn: int = 0
    status: str = "RUNNING"

@dataclass
class AnalysisResult:
    transactions: dict[int, TransactionState] = field(default_factory=dict)
    dirty_pages: dict[tuple[int, int], int] = field(default_factory=dict)

class AriesRecovery:
    def __init__(self, wal):
        self.wal = wal
        self.analysis_result: AnalysisResult | None = None

    def analysis(self, records=None) -> AnalysisResult:
        records = self.wal.read_all() if records is None else list(records)
        state = AnalysisResult()
        for rec in records:
            if rec.txid:
                tx = state.transactions.setdefault(rec.txid, TransactionState(rec.txid))
                tx.last_lsn = rec.lsn
                if rec.type == LogType.COMMIT: tx.status = "COMMITTED"
                elif rec.type == LogType.ABORT: tx.status = "ABORTING"
                elif rec.type == LogType.END: tx.status = "ENDED"
            if rec.type in (LogType.UPDATE, LogType.CLR):
                state.dirty_pages.setdefault((rec.file_id, rec.page_id), rec.lsn)
        self.analysis_result = state
        return state

    def redo(self, records, fetch_page, write_page) -> int:
        redone = 0
        dpt = self.analysis_result.dirty_pages if self.analysis_result else {}
        start_lsn = min(dpt.values(), default=0)
        for rec in records:
            if rec.type not in (LogType.UPDATE, LogType.CLR) or rec.lsn < start_lsn:
                continue
            page = fetch_page(rec.file_id, rec.page_id)
            if getattr(page, "page_lsn", 0) < rec.lsn:
                write_page(rec.file_id, rec.page_id, rec.after_image, rec.lsn)
                redone += 1
        return redone

    def undo(self, records, write_page) -> int:
        """Undo loser transactions by following prevLSN/undoNextLSN chains."""
        if self.analysis_result is None: self.analysis(records)
        by_lsn = {rec.lsn: rec for rec in records}
        undone = 0
        for txid, tx in self.analysis_result.transactions.items():
            if tx.status in ("COMMITTED", "ENDED"):
                continue
            next_lsn = tx.last_lsn
            while next_lsn:
                rec = by_lsn.get(next_lsn)
                if rec is None:
                    raise ValueError(f"broken WAL transaction chain at LSN {next_lsn}")
                if rec.type == LogType.CLR:
                    next_lsn = rec.undo_next_lsn
                    continue
                if rec.type == LogType.UPDATE:
                    clr_lsn = self.wal.append(LogRecord(0, LogType.CLR, txid, rec.file_id,
                        rec.page_id, undo_next_lsn=rec.prev_lsn,
                        before_image=rec.after_image, after_image=rec.before_image), force=True)
                    write_page(rec.file_id, rec.page_id, rec.before_image, clr_lsn)
                    undone += 1
                next_lsn = rec.prev_lsn
            self.wal.append(LogRecord(0, LogType.END, txid), force=True)
        return undone

    def recover(self, fetch_page, write_page) -> dict[str, int]:
        records = self.wal.read_all()
        analysis = self.analysis(records)
        redone = self.redo(records, fetch_page, write_page)
        undone = self.undo(records, write_page)
        return {"transactions": len(analysis.transactions), "dirty_pages": len(analysis.dirty_pages),
                "redone": redone, "undone": undone}

class BufferPoolPageIO:
    """Adapter implementing the callbacks expected by AriesRecovery."""
    @dataclass(frozen=True)
    class PageLSN:
        page_lsn: int

    def __init__(self, buffer_pool): self.bp = buffer_pool

    def fetch_page(self, file_id: int, page_id: int):
        page = self.bp.fetch_page(file_id, page_id)
        try: return self.PageLSN(page.page_lsn)
        finally: self.bp.unpin_page(file_id, page_id, False)

    def write_page(self, file_id: int, page_id: int, image: bytes, lsn: int):
        page = self.bp.fetch_page(file_id, page_id)
        try:
            if len(image) != len(page.data): raise ValueError("WAL page image has the wrong size")
            page.data[:] = image
            # Restore the LSN after replacing the complete page image.
            page.set_page_lsn(lsn)
        finally: self.bp.unpin_page(file_id, page_id, True)

# Conventional alias
ARIES = AriesRecovery
