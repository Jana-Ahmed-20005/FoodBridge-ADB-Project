"""P3 transaction lifecycle and integration boundary for WAL/locking."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from threading import RLock
from typing import Any, Protocol

from engine.transactions.mvcc import MVCCStore
from engine.recovery.log_record import LogRecord, LogType
from engine.storage.page import Page
from engine.transactions.lock_manager import LockMode, LockTimeoutError
from engine.transactions.deadlock import DeadlockError


class TransactionError(RuntimeError):
    pass


class TransactionStatus(str, Enum):
    ACTIVE = "ACTIVE"
    COMMITTED = "COMMITTED"
    ABORTED = "ABORTED"


class LockManagerProtocol(Protocol):
    def acquire(self, tx_id: int, resource_id: Any, mode: LockMode = LockMode.EXCLUSIVE, *, timeout: float | None = None) -> Any: ...
    def release_all(self, txid: int) -> Any: ...


@dataclass
class Transaction:
    txid: int
    snapshot_ts: int
    status: TransactionStatus = TransactionStatus.ACTIVE
    writes: dict[tuple[str, Any], tuple[Any, bool]] = field(default_factory=dict)
    physical_updates: list[tuple[int, int, bytes, bytes, int]] = field(default_factory=list)

    def _check_active(self):
        if self.status is not TransactionStatus.ACTIVE:
            raise TransactionError(f"transaction {self.txid} is {self.status.value.lower()}")

    def get(self, table: str, key: Any):
        self._check_active()
        staged = self.writes.get((table, key))
        if staged is not None:
            value, deleted = staged
            return None if deleted else value
        return self.manager.mvcc.read(table, key, self.snapshot_ts)

    def put(self, table: str, key: Any, value: Any):
        self._check_active()
        self.writes[(table, key)] = (value, False)

    def delete(self, table: str, key: Any):
        self._check_active()
        self.writes[(table, key)] = (None, True)

    def commit(self):
        self._check_active()
        return self.manager.commit(self)

    def abort(self):
        self._check_active()
        return self.manager.abort(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.status is TransactionStatus.ACTIVE:
            self.abort() if exc_type else self.commit()
        return False


class TransactionManager:
    """Coordinates transaction IDs, WAL lifecycle and the MVCC foundation.

    WAL COMMIT is forced before success is returned. Physical table mutations
    are NOT automatically captured yet: page writes must later be routed via
    log_page_update/apply_page_update or a BufferPool WAL hook.
    """
    def __init__(self, wal, lock_manager: LockManagerProtocol | None = None, mvcc: MVCCStore | None = None):
        self.wal = wal
        self.lock_manager = lock_manager
        self.mvcc = mvcc or MVCCStore()
        self._lock = RLock()
        records = wal.read_all()
        self._next_txid = max((r.txid for r in records), default=0) + 1
        self.active: dict[int, Transaction] = {}

    def begin(self) -> Transaction:
        with self._lock:
            txid = self._next_txid
            self._next_txid += 1
            self.wal.begin(txid)
            tx = Transaction(txid, self.mvcc.clock)
            tx.manager = self
            self.active[txid] = tx
            return tx

    def commit(self, tx: Transaction) -> int:
        with self._lock:
            self._require_active(tx)
            # WAL.commit forces COMMIT (and END) before returning.
            commit_lsn = self.wal.commit(tx.txid)
            self.mvcc.publish(tx.writes)
            tx.status = TransactionStatus.COMMITTED
            self.active.pop(tx.txid, None)
            self._release_locks(tx.txid)
            return commit_lsn

    def abort(self, tx: Transaction) -> int:
        with self._lock:
            self._require_active(tx)
            # Compensate physical page updates in reverse order before ABORT.
            for file_id, page_id, before, after, update_lsn in reversed(tx.physical_updates):
                records = self.wal.read_all()
                original = next((r for r in records if r.lsn == update_lsn), None)
                if original is None:
                    raise TransactionError(f"missing UPDATE record at LSN {update_lsn}")
                clr = LogRecord(0, LogType.CLR, tx.txid, file_id, page_id,
                                undo_next_lsn=original.prev_lsn,
                                before_image=after, after_image=before)
                clr_lsn = self.wal.append(clr, force=True)
                # PhysicalPageUpdate keeps the page pinned only during each operation.
                page = self._physical_buffer_pool.fetch_page(file_id, page_id)
                try:
                    page.data[:] = before
                    page.set_page_lsn(clr_lsn)
                finally:
                    self._physical_buffer_pool.unpin_page(file_id, page_id, True)
            tx.physical_updates.clear()
            abort_lsn = self.wal.abort(tx.txid)
            tx.writes.clear()
            tx.status = TransactionStatus.ABORTED
            self.active.pop(tx.txid, None)
            self._release_locks(tx.txid)
            return abort_lsn

    def acquire_lock(self, tx: Transaction, resource: Any,
                     mode: LockMode | str = LockMode.EXCLUSIVE, *, timeout: float | None = None):
        """Acquire an S/X lock and abort deadlock victims/timeouts safely."""
        self._require_active(tx)
        if self.lock_manager is None:
            raise TransactionError("no lock manager is configured")
        try:
            normalized = mode if isinstance(mode, LockMode) else LockMode(mode)
            return self.lock_manager.acquire(tx.txid, resource, normalized, timeout=timeout)
        except (DeadlockError, LockTimeoutError):
            self.abort(tx)
            raise

    def log_page_update(self, tx: Transaction, file_id: int, page_id: int, before_image: bytes, after_image: bytes) -> int:
        """Append a physical update record; caller remains responsible for page write ordering."""
        self._require_active(tx)
        return self.wal.log_update(tx.txid, file_id, page_id, before_image, after_image)

    def apply_page_update(self, tx: Transaction, file_id: int, page_id: int, before_image: bytes, after_image: bytes, write_page) -> int:
        """WAL-safe page update: force UPDATE before invoking write_page."""
        self._require_active(tx)
        return self.wal.apply_update(tx.txid, file_id, page_id, before_image, after_image, write_page)

    def apply_buffered_page_update(self, tx: Transaction, buffer_pool, file_id: int, page_id: int, mutate_page):
        """Apply one full-page update with WAL-before-data ordering.

        The P2 BufferPool is consumed through its existing public pin/unpin API;
        an exclusive transaction lock serializes writers to this page. The
        frame remains pinned from before-image capture through installation.
        """
        self._require_active(tx)
        self._physical_buffer_pool = buffer_pool
        if self.lock_manager is not None:
            self.acquire_lock(tx, ("page", int(file_id), int(page_id)), "X")
        page = buffer_pool.fetch_page(file_id, page_id)
        frame_id = buffer_pool.page_table[(file_id, page_id)]
        frame = buffer_pool.frames[frame_id]
        was_dirty = frame.is_dirty
        before = bytes(page.data)
        try:
            # Mutate a private page image. Never expose an unlogged intermediate
            # image in the shared BufferPool frame (flushes may run concurrently).
            candidate = Page(page_id, data=bytearray(before))
            mutate_page(candidate)
            candidate.compute_checksum()
            after = bytes(candidate.data)

            def install(fid, pid, image, lsn):
                page.data[:] = image
                page.set_page_lsn(lsn)
                page.compute_checksum()

            lsn = self.wal.apply_update(tx.txid, file_id, page_id, before, after, install)
            buffer_pool.unpin_page(file_id, page_id, True)
            tx.physical_updates.append((file_id, page_id, before, after, lsn))
            return lsn
        except Exception:
            buffer_pool.unpin_page(file_id, page_id, was_dirty)
            raise

    def _require_active(self, tx):
        if not isinstance(tx, Transaction) or self.active.get(tx.txid) is not tx or tx.status is not TransactionStatus.ACTIVE:
            raise TransactionError("transaction is not active in this manager")

    def _release_locks(self, txid):
        if self.lock_manager is not None:
            self.lock_manager.release_all(txid)
