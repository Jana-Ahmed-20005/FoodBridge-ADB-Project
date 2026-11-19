"""Buffer pool with configurable replacement policy.  Owner: P2

fetch_page flow:
 1. in page table -> hit: pin_count += 1, replacer.record_access
 2. miss -> free frame, or replacer.evict()
 3. dirty victim -> write back first
 4. read requested page into the frame
Pinned pages (pin_count > 0) are NEVER evicted.
"""
from dataclasses import dataclass, field
from .disk_manager import DiskManager
from .page import Page
from .replacer import make_replacer


class BufferPoolFullError(Exception):
    pass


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
        self.disk = disk_manager
        self.frames = [Frame() for _ in range(num_frames)]
        self.page_table: dict[tuple[int, int], int] = {}
        self.free_frames = list(range(num_frames))
        self.replacer = make_replacer(policy)
        self.stats = BufferStats()

    def fetch_page(self, file_id: int, page_id: int) -> Page:
        raise NotImplementedError

    def unpin_page(self, file_id: int, page_id: int, is_dirty: bool) -> None:
        raise NotImplementedError

    def new_page(self, file_id: int) -> Page:
        raise NotImplementedError

    def flush_page(self, file_id: int, page_id: int) -> None:
        raise NotImplementedError

    def flush_all(self) -> None:
        raise NotImplementedError
