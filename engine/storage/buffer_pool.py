"""Buffer pool: a fixed number of in-memory frames that cache disk pages.

Owner: P2

How to use it (the rule every caller must follow):

    page = bp.fetch_page(file_id, page_id)     # pins the page
    ... read or modify page ...
    bp.unpin_page(file_id, page_id, is_dirty=True_if_modified)

or, which is harder to get wrong:

    with bp.page(file_id, page_id, write=True) as page:
        page.insert_record(...)

While a page is pinned it can never be evicted, so the Page object you hold
stays valid. Forgetting to unpin is the classic bug: the pool slowly fills
with pinned pages until fetch_page raises BufferPoolFullError.

fetch_page flow:
 1. Page already in a frame  -> hit: pin it, tell the replacer it was used.
 2. Not there                -> miss: take a free frame, or ask the replacer
                                for a victim.
 3. Victim is dirty          -> write it back to disk first.
 4. Read the requested page into the frame and pin it.
"""
from contextlib import contextmanager
from dataclasses import dataclass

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
    def __init__(self, disk_manager: DiskManager, num_frames: int, policy: str = "lru"):
        if num_frames < 1:
            raise ValueError("The buffer pool needs at least one frame")

        self.disk = disk_manager
        self.policy = policy.lower()
        self.frames = [Frame() for _ in range(num_frames)]
        self.page_table: dict[tuple[int, int], int] = {}   # (file_id, page_id) -> frame index
        self.free_frames = list(range(num_frames - 1, -1, -1))   # pop() hands out frame 0 first
        self.replacer = make_replacer(policy)
        self.stats = BufferStats()

    # ------------------------------------------------------------------
    # Main API
    # ------------------------------------------------------------------

    def fetch_page(self, file_id: int, page_id: int) -> Page:
        key = (file_id, page_id)

        frame_id = self.page_table.get(key)
        if frame_id is not None:
            self.stats.hits += 1
            self._pin(frame_id)
            return self.frames[frame_id].page

        self.stats.misses += 1
        frame_id = self._get_frame()

        try:
            data = self.disk.read_page(file_id, page_id)
            page = Page(page_id, data=data)
        except Exception:
            # Give the frame back so a failed read doesn't leak it.
            self.free_frames.append(frame_id)
            raise

        if not page.verify_checksum():
            self.free_frames.append(frame_id)
            raise CorruptPageError(
                f"Checksum mismatch in {self.disk.file_name(file_id)} page {page_id}")

        self._install(frame_id, key, page, dirty=False)
        return page

    def unpin_page(self, file_id: int, page_id: int, is_dirty: bool) -> None:
        frame = self._frame_for(file_id, page_id)
        if frame.pin_count == 0:
            raise RuntimeError(f"Page {page_id} of file {file_id} is not pinned")

        frame.pin_count -= 1
        # Once dirty, a page stays dirty until it is written, even if a later
        # caller only read it.
        frame.is_dirty = frame.is_dirty or is_dirty

        if frame.pin_count == 0:
            self.replacer.set_evictable(self.page_table[(file_id, page_id)], True)

    def new_page(self, file_id: int, page_type: PageType = PageType.HEAP) -> Page:
        """Allocate a brand-new page on disk and return it pinned.

        It is marked dirty right away so its formatted header reaches the disk
        even if the caller never modifies it.
        """
        frame_id = self._get_frame()
        try:
            page_id = self.disk.allocate_page(file_id)
        except Exception:
            self.free_frames.append(frame_id)
            raise

        page = Page(page_id, page_type)
        self._install(frame_id, (file_id, page_id), page, dirty=True)
        return page

    def flush_page(self, file_id: int, page_id: int) -> None:
        """Write the page to disk if it is in the pool and dirty."""
        frame_id = self.page_table.get((file_id, page_id))
        if frame_id is not None:
            self._write_back(self.frames[frame_id])

    def flush_all(self) -> None:
        for frame in self.frames:
            if frame.key is not None:
                self._write_back(frame)

    def delete_page(self, file_id: int, page_id: int) -> None:
        """Drop a page from the pool and give it back to the disk manager."""
        key = (file_id, page_id)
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
        """Pin a page for the duration of a `with` block, then unpin it.

        write=True marks the page dirty on exit.
        """
        p = self.fetch_page(file_id, page_id)
        try:
            yield p
        finally:
            self.unpin_page(file_id, page_id, is_dirty=write)

    # ------------------------------------------------------------------
    # Introspection (tests and benchmarks)
    # ------------------------------------------------------------------

    def pin_count(self, file_id: int, page_id: int) -> int:
        frame_id = self.page_table.get((file_id, page_id))
        return 0 if frame_id is None else self.frames[frame_id].pin_count

    def is_cached(self, file_id: int, page_id: int) -> bool:
        return (file_id, page_id) in self.page_table

    def reset_stats(self) -> None:
        self.stats = BufferStats()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _pin(self, frame_id: int) -> None:
        self.frames[frame_id].pin_count += 1
        self.replacer.record_access(frame_id)
        self.replacer.set_evictable(frame_id, False)

    def _install(self, frame_id: int, key, page: Page, dirty: bool) -> None:
        self.frames[frame_id] = Frame(page=page, key=key, pin_count=0, is_dirty=dirty)
        self.page_table[key] = frame_id
        self._pin(frame_id)

    def _get_frame(self) -> int:
        """Find a frame to put a new page in, evicting one if necessary."""
        if self.free_frames:
            return self.free_frames.pop()

        victim = self.replacer.evict()
        if victim is None:
            raise BufferPoolFullError(
                f"All {len(self.frames)} frames are pinned. "
                "Is some caller forgetting to unpin_page()?")

        frame = self.frames[victim]
        if frame.is_dirty:
            self.stats.dirty_writebacks += 1
        self._write_back(frame)

        del self.page_table[frame.key]
        self.frames[victim] = Frame()
        self.stats.evictions += 1
        return victim

    def _write_back(self, frame: Frame) -> None:
        if not frame.is_dirty:
            return
        file_id, page_id = frame.key
        # Refresh the checksum on the way out. Page methods already keep it up
        # to date, but a caller that edits page.data directly (B+ Tree nodes,
        # for example) would otherwise produce a page that fails on next read.
        frame.page.compute_checksum()
        self.disk.write_page(file_id, page_id, frame.page.data)
        frame.is_dirty = False

    def _frame_for(self, file_id: int, page_id: int) -> Frame:
        frame_id = self.page_table.get((file_id, page_id))
        if frame_id is None:
            raise KeyError(f"Page {page_id} of file {file_id} is not in the buffer pool")
        return self.frames[frame_id]
