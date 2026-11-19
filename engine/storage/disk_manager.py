"""Disk manager: reads/writes fixed-size pages to files.  Owner: P2 (Phase 1)

- One file per table (one per column in the column layout).
- Page 0 of every file is the header page: page count + free-list head.
- Counts disk_reads / disk_writes for the benchmarks.
- M2: every read/write passes through a PageCodec (encryption hook).
"""
from .page import PAGE_SIZE
from .codec import PageCodec, NoOpCodec


class DiskManager:
    def __init__(self, data_dir: str, codec: PageCodec | None = None):
        self.data_dir = data_dir
        self.codec = codec or NoOpCodec()
        self.disk_reads = 0
        self.disk_writes = 0

    def open_file(self, file_name: str) -> int:
        """Open or create a file; return its file_id."""
        raise NotImplementedError

    def read_page(self, file_id: int, page_id: int) -> bytearray:
        raise NotImplementedError

    def write_page(self, file_id: int, page_id: int, data: bytes) -> None:
        raise NotImplementedError

    def allocate_page(self, file_id: int) -> int:
        raise NotImplementedError

    def deallocate_page(self, file_id: int, page_id: int) -> None:
        raise NotImplementedError

    def sync(self) -> None:
        """os.fsync every open file."""
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def reset_stats(self) -> None:
        self.disk_reads = 0
        self.disk_writes = 0
