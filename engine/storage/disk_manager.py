"""Disk manager: the only part of the engine that touches data files.

Owner: P2

Everything above us (buffer pool, heap files, B+ Tree pages) thinks in terms of
(file_id, page_id). This module turns that into "seek to page_id * 4096 in this
file and read/write 4096 bytes".

File layout
-----------
Page 0 of every file is a small header page that belongs to the disk manager:

    offset  size  field
    0       4     magic  b"FBDB"
    4       2     format version
    6       4     page_count       (includes page 0 itself)
    10      2     free_count       (how many ids are in the free list below)
    12      ...   free page ids    (uint32 each)

Data pages start at page 1. Deallocated pages go into the free list and are
handed out again by allocate_page before the file is extended.

The header page is never encrypted and never counted in disk_reads /
disk_writes, because the benchmarks are about data pages.

Files are opened unbuffered, so every write goes straight to the OS. The data
survives the Python process exiting; sync() additionally forces it onto the
physical disk with fsync.
"""
import os
import struct

from .codec import NoOpCodec, PageCodec
from .page import PAGE_SIZE

MAGIC = b"FBDB"
FORMAT_VERSION = 1

_HEADER_FORMAT = "<4sHIH"
_HEADER_SIZE = struct.calcsize(_HEADER_FORMAT)          # 12 bytes
_FREE_ID_SIZE = 4
# The free list lives inside page 0, so it can hold at most this many ids.
MAX_FREE_PAGES = (PAGE_SIZE - _HEADER_SIZE) // _FREE_ID_SIZE   # 1021

HEADER_PAGE_ID = 0


class DiskError(Exception):
    """Bad page id, unknown file, corrupt header, ..."""


class _OpenFile:
    """What we remember about one open data file."""

    def __init__(self, name: str, path: str, handle):
        self.name = name
        self.path = path
        self.handle = handle
        self.page_count = 1          # page 0 always exists
        self.free_pages: list[int] = []


class DiskManager:
    def __init__(self, data_dir: str, codec: PageCodec | None = None):
        self.data_dir = data_dir
        self.codec = codec or NoOpCodec()
        self.disk_reads = 0
        self.disk_writes = 0

        os.makedirs(data_dir, exist_ok=True)

        self._files: dict[int, _OpenFile] = {}
        self._ids_by_name: dict[str, int] = {}
        self._next_file_id = 0

    # ------------------------------------------------------------------
    # Files
    # ------------------------------------------------------------------

    def open_file(self, file_name: str) -> int:
        """Open (or create) a data file and return its file_id.

        Opening the same name twice returns the same id, so different parts of
        the engine can ask for "donations.tbl" without coordinating.
        """
        if file_name in self._ids_by_name:
            return self._ids_by_name[file_name]

        # File names come from table/column names; don't let one escape the
        # data directory (e.g. "../../etc/passwd").
        if not file_name or os.path.basename(file_name) != file_name or file_name in (".", ".."):
            raise DiskError(f"Invalid file name: {file_name!r}")

        path = os.path.join(self.data_dir, file_name)
        is_new = not os.path.exists(path)

        handle = open(path, "w+b" if is_new else "r+b", buffering=0)
        f = _OpenFile(file_name, path, handle)

        if is_new:
            self._write_header(f)
        else:
            self._read_header(f)

        file_id = self._next_file_id
        self._next_file_id += 1
        self._files[file_id] = f
        self._ids_by_name[file_name] = file_id
        return file_id

    def file_name(self, file_id: int) -> str:
        return self._file(file_id).name

    def num_pages(self, file_id: int) -> int:
        """Number of page slots in the file, page 0 included."""
        return self._file(file_id).page_count

    def data_page_ids(self, file_id: int) -> list[int]:
        """All allocated data pages, in order (handy for full scans)."""
        f = self._file(file_id)
        free = set(f.free_pages)
        return [pid for pid in range(1, f.page_count) if pid not in free]

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------

    def read_page(self, file_id: int, page_id: int) -> bytearray:
        f = self._file(file_id)
        self._check_data_page(f, page_id)

        f.handle.seek(page_id * PAGE_SIZE)
        raw = f.handle.read(PAGE_SIZE)
        if len(raw) != PAGE_SIZE:
            raise DiskError(f"Short read on {f.name} page {page_id}: got {len(raw)} bytes")

        self.disk_reads += 1
        return bytearray(self.codec.decode(raw))

    def write_page(self, file_id: int, page_id: int, data: bytes) -> None:
        if len(data) != PAGE_SIZE:
            raise DiskError(f"A page must be exactly {PAGE_SIZE} bytes, got {len(data)}")

        f = self._file(file_id)
        self._check_data_page(f, page_id)

        encoded = self.codec.encode(bytes(data))
        if len(encoded) != PAGE_SIZE:
            # Pages are addressed by position, so a codec must not change the size.
            raise DiskError("Codec changed the page size")

        f.handle.seek(page_id * PAGE_SIZE)
        f.handle.write(encoded)
        self.disk_writes += 1

    def allocate_page(self, file_id: int) -> int:
        """Return a page id that is ready to use.

        Reuses a freed page if there is one, otherwise grows the file. The page
        is filled with zeros (through the codec), which Page() recognises as
        "never used" and formats.
        """
        f = self._file(file_id)

        if f.free_pages:
            page_id = f.free_pages.pop()
        else:
            page_id = f.page_count
            f.page_count += 1

        # Write the page before the header: if we crash in between, the worst
        # case is an unused page at the end of the file, never a header that
        # points at a page that was never written.
        self.write_page(file_id, page_id, bytes(PAGE_SIZE))
        self._write_header(f)
        return page_id

    def deallocate_page(self, file_id: int, page_id: int) -> None:
        f = self._file(file_id)
        self._check_data_page(f, page_id)

        if page_id in f.free_pages:
            raise DiskError(f"Page {page_id} of {f.name} is already free")

        if len(f.free_pages) >= MAX_FREE_PAGES:
            # The free list is full. We simply don't track this page: the file
            # keeps a little dead space, but nothing breaks. Fine for a course
            # project; a real system would chain extra free-list pages.
            return

        f.free_pages.append(page_id)
        self._write_header(f)

    # ------------------------------------------------------------------
    # Housekeeping
    # ------------------------------------------------------------------

    def sync(self) -> None:
        """Force everything written so far onto the physical disk."""
        for f in self._files.values():
            f.handle.flush()
            os.fsync(f.handle.fileno())

    def close(self) -> None:
        for f in self._files.values():
            self._write_header(f)
            f.handle.flush()
            os.fsync(f.handle.fileno())
            f.handle.close()
        self._files.clear()
        self._ids_by_name.clear()

    def reset_stats(self) -> None:
        self.disk_reads = 0
        self.disk_writes = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _file(self, file_id: int) -> _OpenFile:
        try:
            return self._files[file_id]
        except KeyError:
            raise DiskError(f"Unknown file_id {file_id}") from None

    @staticmethod
    def _check_data_page(f: _OpenFile, page_id: int) -> None:
        if page_id == HEADER_PAGE_ID:
            raise DiskError("Page 0 is the file header and is managed by the disk manager")
        if page_id < 0 or page_id >= f.page_count:
            raise DiskError(f"Page {page_id} does not exist in {f.name} ({f.page_count} pages)")

    def _write_header(self, f: _OpenFile) -> None:
        header = bytearray(PAGE_SIZE)
        struct.pack_into(_HEADER_FORMAT, header, 0, MAGIC, FORMAT_VERSION,
                         f.page_count, len(f.free_pages))
        for i, pid in enumerate(f.free_pages):
            struct.pack_into("<I", header, _HEADER_SIZE + i * _FREE_ID_SIZE, pid)

        f.handle.seek(0)
        f.handle.write(header)

    def _read_header(self, f: _OpenFile) -> None:
        f.handle.seek(0)
        header = f.handle.read(PAGE_SIZE)
        if len(header) != PAGE_SIZE:
            raise DiskError(f"{f.name} is too short to be a FoodBridge data file")

        magic, version, page_count, free_count = struct.unpack_from(_HEADER_FORMAT, header, 0)
        if magic != MAGIC:
            raise DiskError(f"{f.name} is not a FoodBridge data file")
        if version != FORMAT_VERSION:
            raise DiskError(f"{f.name} uses format version {version}, expected {FORMAT_VERSION}")

        f.page_count = page_count
        f.free_pages = [
            struct.unpack_from("<I", header, _HEADER_SIZE + i * _FREE_ID_SIZE)[0]
            for i in range(free_count)
        ]
