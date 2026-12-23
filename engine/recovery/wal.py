"""Append-only, fsync-capable write-ahead log."""
from __future__ import annotations
import os, threading
from .log_record import LogRecord, LogType

class WAL:
    def __init__(self, path: str, *, sync_on_append: bool = False, create: bool = True):
        self.path = os.fspath(path)
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        mode = "a+b" if create else "r+b"
        self._file = open(self.path, mode)
        self._lock = threading.RLock()
        self.sync_on_append = sync_on_append
        self._file.seek(0, os.SEEK_END)
        self._next_lsn = self._file.tell() + 1
        self._last_by_tx: dict[int, int] = {}
        # Rebuild transaction chains and validate the existing log.
        for rec in self.read_all():
            self._next_lsn = max(self._next_lsn, rec.lsn + len(rec.encode()))
            if rec.txid:
                self._last_by_tx[rec.txid] = rec.lsn

    def append(self, record: LogRecord, *, force: bool | None = None) -> int:
        with self._lock:
            lsn = self._next_lsn
            rec = LogRecord(lsn, record.type, record.txid, record.file_id, record.page_id,
                            record.prev_lsn or self._last_by_tx.get(record.txid, 0),
                            record.undo_next_lsn, record.before_image, record.after_image, record.payload)
            raw = rec.encode()
            self._file.seek(0, os.SEEK_END)
            actual = self._file.tell() + 1
            if actual != lsn:
                lsn = actual
                rec = LogRecord(lsn, rec.type, rec.txid, rec.file_id, rec.page_id, rec.prev_lsn,
                                rec.undo_next_lsn, rec.before_image, rec.after_image, rec.payload)
                raw = rec.encode()
            self._file.write(raw)
            self._next_lsn = lsn + len(raw)
            if rec.txid:
                self._last_by_tx[rec.txid] = lsn
            if self.sync_on_append if force is None else force:
                self.flush()
            return lsn

    def begin(self, txid: int) -> int:
        return self.append(LogRecord(0, LogType.BEGIN, txid))
    def log_update(self, txid: int, file_id: int, page_id: int, before_image: bytes, after_image: bytes) -> int:
        return self.append(LogRecord(0, LogType.UPDATE, txid, file_id, page_id,
                                     before_image=bytes(before_image), after_image=bytes(after_image)))

    def apply_update(self, txid: int, file_id: int, page_id: int, before_image: bytes, after_image: bytes, write_page) -> int:
        """Enforce WAL ordering: force the log record before writing its page."""
        lsn = self.log_update(txid, file_id, page_id, before_image, after_image)
        self.flush()
        write_page(file_id, page_id, bytes(after_image), lsn)
        return lsn
    def commit(self, txid: int) -> int:
        lsn = self.append(LogRecord(0, LogType.COMMIT, txid), force=True)
        self.append(LogRecord(0, LogType.END, txid), force=True)
        return lsn
    def abort(self, txid: int) -> int:
        return self.append(LogRecord(0, LogType.ABORT, txid), force=True)
    def force(self, lsn: int) -> None:
        """Make every WAL record through *lsn* durable before a page is written.

        LSNs are byte offsets in this WAL. This implementation forces the
        complete current WAL (which is stronger than forcing only a prefix).
        """
        if isinstance(lsn, bool) or not isinstance(lsn, int) or lsn < 0:
            raise ValueError("lsn must be a non-negative integer")
        with self._lock:
            if lsn and lsn >= self._next_lsn:
                raise ValueError(f"LSN {lsn} does not exist in this WAL")
            self.flush()

    def flush_up_to(self, lsn: int) -> None:
        """Compatibility alias for callers that use force-by-LSN terminology."""
        self.force(lsn)

    def flush(self) -> None:
        with self._lock:
            self._file.flush(); os.fsync(self._file.fileno())
    def read_all(self) -> list[LogRecord]:
        with self._lock:
            self._file.flush()
            pos = self._file.tell(); self._file.seek(0); data = self._file.read(); self._file.seek(pos)
        records, offset = [], 0
        while offset < len(data):
            rec, offset = LogRecord.decode_from(data, offset)
            records.append(rec)
        return records
    def close(self) -> None:
        if not self._file.closed:
            self.flush(); self._file.close()
    def __enter__(self): return self
    def __exit__(self, *exc): self.close()
