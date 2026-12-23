"""Buffer pool: fixed in-memory frames caching disk pages, with WAL-safe page updates. Owner: P2."""
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field

from .disk_manager import DiskManager
from .page import Page, PageType
from .replacer import make_replacer


class BufferPoolFullError(Exception):
    """Every frame is pinned, so nothing can be evicted."""


class CorruptPageError(Exception):
    """A page read from disk failed its checksum."""


@dataclass
class Frame:
    page: Page | None = None
    key: tuple[int, int] | None = None   # (file_id, page_id)
    pin_count: int = 0
    is_dirty: bool = False
    wal: object | None = None
    latch: threading.RLock = field(default_factory=threading.RLock)


@dataclass
class BufferStats:
    hits: int = 0
    misses: int = 0
    evictions: int = 0
    dirty_writebacks: int = 0

    @property
    def hit_ratio(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0


class BufferPool:
    def __init__(self, disk_manager: DiskManager, num_frames: int, policy: str = "lru", wal=None):
        if num_frames < 1:
            raise ValueError("The buffer pool needs at least one frame")

        self.disk = disk_manager
        self.policy = policy.lower()
        self._wal = wal
        self._mu = threading.RLock()  # guards page_table, free_frames, replacer, stats only
        self.frames = [Frame() for _ in range(num_frames)]
        self.page_table: dict[tuple[int, int], int] = {}
        self.free_frames = list(range(num_frames - 1, -1, -1))
        self.replacer = make_replacer(policy)
        self.stats = BufferStats()

    # Main API

    def fetch_page(self, file_id: int, page_id: int) -> Page:
        key = (file_id, page_id)
        with self._mu:
            frame_id = self.page_table.get(key)
            if frame_id is not None:
                self.stats.hits += 1
                self._pin(frame_id)
                return self.frames[frame_id].page

            self.stats.misses += 1
            frame_id, evict_frame = self._reserve_frame()

        # Evict old dirty page outside the global lock
        if evict_frame is not None:
            self._write_back(evict_frame)
            with self._mu:
                if evict_frame.key in self.page_table:
                    del self.page_table[evict_frame.key]
                self.frames[frame_id] = Frame()
                self.stats.evictions += 1

        # Read new page outside the global lock
        try:
            data = self.disk.read_page(file_id, page_id)
            page = Page(page_id, data=data)
            if not page.verify_checksum():
                raise CorruptPageError(
                    f"Checksum mismatch in {self.disk.file_name(file_id)} page {page_id}"
                )
        except Exception:
            with self._mu:
                self.free_frames.append(frame_id)
            raise

        with self._mu:
            self._install(frame_id, key, page, dirty=False)
            return page

    def unpin_page(self, file_id: int, page_id: int, is_dirty: bool) -> None:
        with self._mu:
            frame = self._frame_for(file_id, page_id)
            if frame.pin_count == 0:
                raise RuntimeError(f"Page {page_id} of file {file_id} is not pinned")
            frame.pin_count -= 1
            frame.is_dirty = frame.is_dirty or is_dirty
            if frame.pin_count == 0:
                self.replacer.set_evictable(self.page_table[(file_id, page_id)], True)

    def new_page(self, file_id: int, page_type: PageType = PageType.HEAP) -> Page:
        with self._mu:
            frame_id, evict_frame = self._reserve_frame()

        if evict_frame is not None:
            self._write_back(evict_frame)
            with self._mu:
                if evict_frame.key in self.page_table:
                    del self.page_table[evict_frame.key]
                self.frames[frame_id] = Frame()
                self.stats.evictions += 1

        try:
            page_id = self.disk.allocate_page(file_id)
        except Exception:
            with self._mu:
                self.free_frames.append(frame_id)
            raise

        page = Page(page_id, page_type)
        with self._mu:
            self._install(frame_id, (file_id, page_id), page, dirty=True)
            return page

    def apply_page_update(self, txid: int, file_id: int, page_id: int, mutate_page, wal) -> int:
        """Apply a WAL-logged update to a page safely.

        1. Pins and exclusively latches the target frame.
        2. Copies the page before-image, previous dirty state, and page LSN.
        3. Runs `mutate_page(working_page)` on a private copy.
        4. Appends and flushes the WAL UPDATE record before touching the live page.
        5. Installs the after-image and sets `page_lsn` to the returned WAL LSN.
        6. On any error, keeps the original page bytes, dirty state, and LSN intact.
        7. Always releases the latch and unpins the page.

        Returns:
            int: The WAL LSN assigned to the UPDATE record.

        Raises:
            Any exception thrown by `fetch_page`, `mutate_page`, or `wal` after
            restoring/preserving the frame state and releasing locks/pins.
        """
        page = self.fetch_page(file_id, page_id)
        with self._mu:
            frame = self._frame_for(file_id, page_id)

        installed = False
        try:
            with frame.latch:
                before_image = bytes(page.data)
                was_dirty = frame.is_dirty
                old_lsn = page.page_lsn

                working = Page(page.page_id, data=bytearray(before_image))
                mutate_page(working)
                after_image = bytes(working.data)

                # Force WAL before installing the after-image on the cached frame.
                lsn = wal.log_update(txid, file_id, page_id, before_image, after_image)
                wal.flush()

                page.data[:] = after_image
                try:
                    page.set_page_lsn(lsn)
                except Exception:
                    page.data[:] = before_image
                    if page.page_lsn != old_lsn:
                        page.set_page_lsn(old_lsn)
                    frame.is_dirty = was_dirty
                    raise

                frame.is_dirty = True
                frame.wal = wal
                with self._mu:
                    self._wal = wal
                installed = True
                return lsn
        finally:
            self.unpin_page(file_id, page_id, is_dirty=installed)

    def flush_page(self, file_id: int, page_id: int) -> None:
        with self._mu:
            frame_id = self.page_table.get((file_id, page_id))
            frame = self.frames[frame_id] if frame_id is not None else None
        if frame is not None:
            self._write_back(frame)

    def flush_all(self) -> None:
        with self._mu:
            frames = [f for f in self.frames if f.key is not None]
        for frame in frames:
            self._write_back(frame)

    def delete_page(self, file_id: int, page_id: int) -> None:
        key = (file_id, page_id)
        with self._mu:
            frame_id = self.page_table.get(key)
            if frame_id is not None:
                frame = self.frames[frame_id]
                if frame.pin_count > 0:
                    raise RuntimeError(f"Cannot delete page {page_id}: it is still pinned")
                self.replacer.remove(frame_id)
                del self.page_table[key]
                self.frames[frame_id] = Frame()
                self.free_frames.append(frame_id)
        self.disk.deallocate_page(file_id, page_id)

    @contextmanager
    def page(self, file_id: int, page_id: int, write: bool = False):
        p = self.fetch_page(file_id, page_id)
        try:
            yield p
        finally:
            self.unpin_page(file_id, page_id, is_dirty=write)

    # Introspection (tests and benchmarks)

    def pin_count(self, file_id: int, page_id: int) -> int:
        with self._mu:
            frame_id = self.page_table.get((file_id, page_id))
            return 0 if frame_id is None else self.frames[frame_id].pin_count

    def is_cached(self, file_id: int, page_id: int) -> bool:
        with self._mu:
            return (file_id, page_id) in self.page_table

    def reset_stats(self) -> None:
        with self._mu:
            self.stats = BufferStats()

    # Internals (callers hold self._mu for _pin, _install, _reserve_frame, _frame_for)

    def _pin(self, frame_id: int) -> None:
        self.frames[frame_id].pin_count += 1
        self.replacer.record_access(frame_id)
        self.replacer.set_evictable(frame_id, False)

    def _install(self, frame_id: int, key, page: Page, dirty: bool) -> None:
        self.frames[frame_id] = Frame(page=page, key=key, pin_count=0, is_dirty=dirty)
        self.page_table[key] = frame_id
        self._pin(frame_id)

    def _reserve_frame(self) -> tuple[int, Frame | None]:
        if self.free_frames:
            return self.free_frames.pop(), None

        victim = self.replacer.evict()
        if victim is None:
            raise BufferPoolFullError(
                f"All {len(self.frames)} frames are pinned. "
                "Is some caller forgetting to unpin_page()?"
            )
        frame = self.frames[victim]
        if frame.is_dirty:
            self.stats.dirty_writebacks += 1
        return victim, frame

    def _write_back(self, frame: Frame) -> None:
        # Hold only the per-frame latch during WAL flush and disk write.
        with frame.latch:
            if not frame.is_dirty or frame.key is None or frame.page is None:
                return
            file_id, page_id = frame.key
            wal = frame.wal if frame.wal is not None else self._wal
            if wal is not None and frame.page.page_lsn > 0:
                # The page must never reach disk before the WAL record that
                # produced its current image is durable.
                if hasattr(wal, "force"):
                    wal.force(frame.page.page_lsn)
                else:
                    wal.flush()
            frame.page.compute_checksum()
            self.disk.write_page(file_id, page_id, frame.page.data)
            frame.is_dirty = False

    def _frame_for(self, file_id: int, page_id: int) -> Frame:
        frame_id = self.page_table.get((file_id, page_id))
        if frame_id is None:
            raise KeyError(f"Page {page_id} of file {file_id} is not in the buffer pool")
        return self.frames[frame_id]
