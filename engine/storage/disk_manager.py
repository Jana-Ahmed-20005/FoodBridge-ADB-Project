"""Disk manager: the only part of the engine that touches data files.

Owner: P2

Everything above us (buffer pool, heap files, B+ Tree pages) thinks in terms of
(file_id, page_id) and plain 4096-byte pages. This module turns that into
"seek to the right offset in this file and read/write one page", passing every
data page through the codec (encryption hook) on the way.

Logical vs physical page size
-----------------------------
A page is always 4096 bytes for the rest of the engine (the logical size).
On disk it may be bigger: AES-GCM adds 32 bytes (magic, nonce, tag), so each
encrypted page takes 4128 bytes (the physical size). The header page is never
encrypted and is always 4096 bytes, which gives:

    offset(page_id) = 4096 + (page_id - 1) * physical_page_size

File layout
-----------
Page 0 of every file is a plain header page owned by the disk manager:

    offset  size  field
    0       4     magic  b"FBDB"
    4       2     format version (2)
    6       1     encoding mode (0 = none, 1 = AES-GCM)
    7       1     reserved
    8       4     physical page size (4096 or 4128)
    12      16    file uuid  (random, fixed for the life of the file)
    28      8     key id     (fingerprint of the key; zeros if unencrypted)
    36      4     page_count (includes page 0 itself)
    40      2     free_count
    42      ...   free page ids (uint32 each)
    4092    4     CRC32 of bytes 0..4091

Data pages start at page 1. Freed pages go into the free list and are handed
out again before the file grows.

Why the file uuid: the codec authenticates each page together with
(file uuid, page id), so an encrypted page only decrypts where it was written.
file_id can't be used for that: it is just the order in which files were
opened in this process and can differ after a restart.

Files are opened unbuffered, so every write goes straight to the OS. sync()
additionally forces it onto the physical disk with fsync.
"""
import os
import struct
import zlib

from .codec import CodecError, MODE_NONE, NoOpCodec, PageCodec
from .page import PAGE_SIZE

MAGIC = b"FBDB"
FORMAT_VERSION = 2

HEADER_PAGE_SIZE = PAGE_SIZE      # page 0 is never encrypted
_HEADER_FORMAT = "<4sHBBI16s8sIH"
_HEADER_SIZE = struct.calcsize(_HEADER_FORMAT)          # 42 bytes
_CRC_OFFSET = HEADER_PAGE_SIZE - 4
_FREE_ID_SIZE = 4
# The free list lives inside page 0, so it can hold at most this many ids.
MAX_FREE_PAGES = (_CRC_OFFSET - _HEADER_SIZE) // _FREE_ID_SIZE   # 1012

HEADER_PAGE_ID = 0


class DiskError(Exception):
    """Bad page id, unknown file, corrupt header, wrong codec or key, ..."""


class PageAuthError(DiskError):
    """An encrypted page failed authentication: tampered with, moved, or wrong key."""


class _OpenFile:
    """What we remember about one open data file."""

    def __init__(self, name: str, path: str, handle):
        self.name = name
        self.path = path
        self.handle = handle
        self.page_count = 1          # page 0 always exists
        self.free_pages: list[int] = []
        self.uuid = b""
        self.physical_page_size = PAGE_SIZE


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

        try:
            if is_new:
                f.uuid = os.urandom(16)
                f.physical_page_size = PAGE_SIZE + self.codec.overhead
                self._write_header(f)
            else:
                self._read_header(f)
        except Exception:
            handle.close()
            raise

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

    def physical_page_size(self, file_id: int) -> int:
        return self._file(file_id).physical_page_size

    def is_encrypted(self, file_id: int) -> bool:
        self._file(file_id)   # validates the id
        return self.codec.mode != MODE_NONE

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

        f.handle.seek(self._offset(f, page_id))
        raw = f.handle.read(f.physical_page_size)
        if len(raw) != f.physical_page_size:
            raise DiskError(f"Short read on {f.name} page {page_id}: got {len(raw)} bytes")

        try:
            data = self.codec.decode(raw, self._aad(f, page_id))
        except CodecError as e:
            raise PageAuthError(
                f"{f.name} page {page_id} failed authentication "
                f"(tampered with, moved, or encrypted with another key)") from e

        if len(data) != PAGE_SIZE:
            raise DiskError(f"Codec returned {len(data)} bytes for {f.name} page {page_id}")

        self.disk_reads += 1
        return bytearray(data)

    def write_page(self, file_id: int, page_id: int, data: bytes) -> None:
        if len(data) != PAGE_SIZE:
            raise DiskError(f"A page must be exactly {PAGE_SIZE} bytes, got {len(data)}")

        f = self._file(file_id)
        self._check_data_page(f, page_id)

        encoded = self.codec.encode(bytes(data), self._aad(f, page_id))
        if len(encoded) != f.physical_page_size:
            # Pages are addressed by position, so every slot must be the same size.
            raise DiskError(f"Codec produced {len(encoded)} bytes, "
                            f"expected {f.physical_page_size}")

        f.handle.seek(self._offset(f, page_id))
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
    def _offset(f: _OpenFile, page_id: int) -> int:
        # Page 0 is always 4096 bytes; every data page after it is one physical slot.
        return HEADER_PAGE_SIZE + (page_id - 1) * f.physical_page_size

    @staticmethod
    def _aad(f: _OpenFile, page_id: int) -> bytes:
        return f.uuid + struct.pack("<I", page_id)

    @staticmethod
    def _check_data_page(f: _OpenFile, page_id: int) -> None:
        if page_id == HEADER_PAGE_ID:
            raise DiskError("Page 0 is the file header and is managed by the disk manager")
        if page_id < 0 or page_id >= f.page_count:
            raise DiskError(f"Page {page_id} does not exist in {f.name} ({f.page_count} pages)")

    def _write_header(self, f: _OpenFile) -> None:
        header = bytearray(HEADER_PAGE_SIZE)
        struct.pack_into(_HEADER_FORMAT, header, 0, MAGIC, FORMAT_VERSION,
                         self.codec.mode, 0, f.physical_page_size,
                         f.uuid, self.codec.key_id(), f.page_count, len(f.free_pages))
        for i, pid in enumerate(f.free_pages):
            struct.pack_into("<I", header, _HEADER_SIZE + i * _FREE_ID_SIZE, pid)
        struct.pack_into("<I", header, _CRC_OFFSET, zlib.crc32(header[:_CRC_OFFSET]))

        f.handle.seek(0)
        f.handle.write(header)

    def _read_header(self, f: _OpenFile) -> None:
        f.handle.seek(0)
        header = f.handle.read(HEADER_PAGE_SIZE)
        if len(header) != HEADER_PAGE_SIZE:
            raise DiskError(f"{f.name} is too short to be a FoodBridge data file")

        magic, version = struct.unpack_from("<4sH", header, 0)
        if magic != MAGIC:
            raise DiskError(f"{f.name} is not a FoodBridge data file")
        if version != FORMAT_VERSION:
            raise DiskError(f"{f.name} uses file format {version}, this engine reads format "
                            f"{FORMAT_VERSION}. Regenerate the data directory.")

        (stored_crc,) = struct.unpack_from("<I", header, _CRC_OFFSET)
        if stored_crc != zlib.crc32(header[:_CRC_OFFSET]):
            raise DiskError(f"The header of {f.name} is corrupt (checksum mismatch)")

        (_, _, mode, _, physical_size, uuid, key_id,
         page_count, free_count) = struct.unpack_from(_HEADER_FORMAT, header, 0)

        # Refuse a mismatch in BOTH directions. If an unencrypted engine could
        # open an encrypted file, or an encrypted engine accepted a file whose
        # header says "not encrypted", someone could edit the (plain) header to
        # switch encryption off and feed us forged pages.
        if mode != self.codec.mode:
            raise DiskError(f"{f.name} was written with encoding mode {mode}, but this "
                            f"DiskManager uses mode {self.codec.mode}. Open it with the right codec.")
        if physical_size != PAGE_SIZE + self.codec.overhead:
            raise DiskError(f"{f.name} has {physical_size}-byte pages, expected "
                            f"{PAGE_SIZE + self.codec.overhead}")
        if key_id != self.codec.key_id():
            raise DiskError(f"{f.name} was encrypted with a different key")
        if free_count > MAX_FREE_PAGES:
            raise DiskError(f"The header of {f.name} has an impossible free list")

        f.physical_page_size = physical_size
        f.uuid = uuid
        f.page_count = page_count
        f.free_pages = [
            struct.unpack_from("<I", header, _HEADER_SIZE + i * _FREE_ID_SIZE)[0]
            for i in range(free_count)
        ]
