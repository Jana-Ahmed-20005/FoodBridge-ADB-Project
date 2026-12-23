"""Slotted page format. Owner: P1.

Layout:
| Header (24 B) | Slot directory -> ... free space ... <- Records |

Header: page_id(I) num_slots(H) free_space_start(H) free_space_end(H)
        page_type(B) flags(B) page_lsn(Q, reserved for M4/ARIES) checksum(I)

Notes:
- A deleted record keeps its slot with length = 0 (tombstone), so RIDs
  (page_id, slot_id) never shift. Tombstone slots are never reused
  (documented limitation: the slot directory only grows).
- Compaction is lazy: delete/update leave holes, and compact() runs only
  when an insert/update needs the space.
- The checksum covers the header (except the checksum field) and the body.
- Page wraps the bytearray it is given WITHOUT copying, so the buffer pool's
  frame sees every change. An all-zero buffer (never-written page returned by
  the DiskManager) is initialised as an empty page.
"""

import struct
import zlib
from enum import IntEnum


PAGE_SIZE = 4096

HEADER_FORMAT = "<IHHHBBQI"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 24 bytes
CHECKSUM_OFFSET = HEADER_SIZE - 4             # checksum is the last header field

SLOT_FORMAT = "<HH"  # (offset, length)
SLOT_SIZE = struct.calcsize(SLOT_FORMAT)  # 4 bytes


class PageType(IntEnum):
    META = 0
    HEAP = 1
    COLUMN = 2
    BTREE_LEAF = 3
    BTREE_INTERNAL = 4
    BLOB = 5


class PageFullError(Exception):
    """Raised when a record cannot fit in the page."""
    pass


class Page:
    def __init__(
        self,
        page_id: int,
        page_type: PageType = PageType.HEAP,
        data: bytearray | None = None
    ):
        self.page_id = page_id

        if data is None:
            self.data = bytearray(PAGE_SIZE)
            self._init_header(page_type)
            return

        # Share the caller's buffer (buffer pool frame) instead of copying it.
        self.data = data if isinstance(data, bytearray) else bytearray(data)

        if len(self.data) != PAGE_SIZE:
            raise ValueError("Page data must be exactly 4096 bytes")

        # Never-written page from the disk: all zeros -> format it.
        if self.data.count(0) == PAGE_SIZE:
            self._init_header(page_type)

    # ---------------------------------------------------------
    # Header operations
    # ---------------------------------------------------------

    def _init_header(self, page_type: PageType) -> None:
        struct.pack_into(
            HEADER_FORMAT,
            self.data,
            0,
            self.page_id,
            0,                  # num_slots
            HEADER_SIZE,        # free_space_start
            PAGE_SIZE,          # free_space_end
            int(page_type),
            0,                  # flags
            0,                  # page_lsn
            0                   # checksum
        )

        self.compute_checksum()

    def _get_header(self):
        return struct.unpack_from(HEADER_FORMAT, self.data, 0)

    def _write_header(
        self,
        num_slots,
        free_space_start,
        free_space_end,
        page_type,
        flags,
        page_lsn,
        checksum
    ):
        struct.pack_into(
            HEADER_FORMAT,
            self.data,
            0,
            self.page_id,
            num_slots,
            free_space_start,
            free_space_end,
            page_type,
            flags,
            page_lsn,
            checksum
        )

    def set_page_type(self, page_type: PageType) -> None:
        """Change the page type (e.g. a fresh page from the buffer pool)."""
        h = self._get_header()
        self._write_header(h[1], h[2], h[3], int(page_type), h[5], h[6], 0)
        self.compute_checksum()
    @property
    def page_lsn(self) -> int:
        """LSN of the latest WAL record reflected on this page."""
        return self._get_header()[6]

    def set_page_lsn(self, lsn: int) -> None:
        if isinstance(lsn, bool) or not isinstance(lsn, int) or lsn < 0 or lsn > 0xFFFFFFFFFFFFFFFF:
            raise ValueError("page LSN must be an unsigned 64-bit integer")
        h = self._get_header()
        self._write_header(h[1], h[2], h[3], h[4], h[5], lsn, 0)
        self.compute_checksum()

    @property
    def num_slots(self) -> int:
        return self._get_header()[1]

    @property
    def num_slots(self) -> int:
        return self._get_header()[1]


    @property
    def page_type(self) -> PageType:
        return PageType(self._get_header()[4])

    # ---------------------------------------------------------
    # Slot operations
    # ---------------------------------------------------------

    def _get_slot(self, slot_id):
        num_slots = self._get_header()[1]

        if slot_id < 0 or slot_id >= num_slots:
            raise IndexError("Invalid slot_id")

        slot_offset = HEADER_SIZE + slot_id * SLOT_SIZE

        return struct.unpack_from(SLOT_FORMAT, self.data, slot_offset)

    def _set_slot(self, slot_id, offset, length):
        slot_offset = HEADER_SIZE + slot_id * SLOT_SIZE

        struct.pack_into(SLOT_FORMAT, self.data, slot_offset, offset, length)

    def _active_records(self):
        records = []

        for slot_id in range(self.num_slots):
            offset, length = self._get_slot(slot_id)

            if length > 0:
                records.append(
                    (slot_id, bytes(self.data[offset:offset + length]))
                )

        return records

    def _live_bytes(self) -> int:
        return sum(length for _, length in
                   (self._get_slot(i) for i in range(self.num_slots)))

    def _total_free(self) -> int:
        """All reclaimable bytes (contiguous gap + holes left by deletes)."""
        slot_dir_end = HEADER_SIZE + self.num_slots * SLOT_SIZE
        return PAGE_SIZE - slot_dir_end - self._live_bytes()

    def records(self):
        """Yield (slot_id, record_bytes) for every live record."""
        yield from self._active_records()

    # ---------------------------------------------------------
    # Record operations
    # ---------------------------------------------------------

    def insert_record(self, record: bytes) -> int:

        if not isinstance(record, bytes):
            raise TypeError("record must be bytes")

        if not record:
            raise ValueError("Empty records are not supported")

        num_slots, free_start, free_end = self._get_header()[1:4]

        required = len(record) + SLOT_SIZE

        if free_end - free_start < required:
            # Not enough contiguous space: compact only if holes would help.
            if self._total_free() < required:
                raise PageFullError("Not enough free space on page")

            self.compact()
            num_slots, free_start, free_end = self._get_header()[1:4]

        # Store the record from the end of the page.
        new_offset = free_end - len(record)
        self.data[new_offset:new_offset + len(record)] = record

        # Add a new slot.
        self._set_slot(num_slots, new_offset, len(record))

        # Update header.
        self._write_header(
            num_slots + 1,
            free_start + SLOT_SIZE,
            new_offset,
            *self._get_header()[4:8]
        )

        self.compute_checksum()

        return num_slots

    def get_record(self, slot_id: int) -> bytes:

        offset, length = self._get_slot(slot_id)

        if length == 0:
            raise KeyError("Record has been deleted")

        return bytes(self.data[offset:offset + length])

    def delete_record(self, slot_id: int) -> None:

        offset, length = self._get_slot(slot_id)

        if length == 0:
            raise KeyError("Record has already been deleted")

        # Tombstone: keep the slot, length = 0. Space is reclaimed lazily.
        self._set_slot(slot_id, offset, 0)

        self.compute_checksum()

    def update_record(self, slot_id: int, record: bytes) -> bool:

        if not isinstance(record, bytes):
            raise TypeError("record must be bytes")

        if not record:
            raise ValueError("Empty records are not supported")

        old_offset, old_length = self._get_slot(slot_id)

        if old_length == 0:
            raise KeyError("Cannot update a deleted record")

        # Smaller or equal: overwrite in place (the tail becomes a hole).
        if len(record) <= old_length:
            self.data[old_offset:old_offset + len(record)] = record
            self._set_slot(slot_id, old_offset, len(record))
            self.compute_checksum()
            return True

        # Larger: it must fit once the old copy is released.
        if len(record) > self._total_free() + old_length:
            return False  # page left untouched

        # Release the old copy, compact only if the gap is too small.
        self._set_slot(slot_id, old_offset, 0)

        free_start, free_end = self._get_header()[2:4]

        if free_end - free_start < len(record):
            self.compact()
            free_start, free_end = self._get_header()[2:4]

        new_offset = free_end - len(record)
        self.data[new_offset:new_offset + len(record)] = record

        # Same slot id, so the RID stays valid.
        self._set_slot(slot_id, new_offset, len(record))

        self._write_header(
            self.num_slots,
            free_start,
            new_offset,
            *self._get_header()[4:8]
        )

        self.compute_checksum()

        return True

    # ---------------------------------------------------------
    # Free space management
    # ---------------------------------------------------------

    def free_space(self) -> int:
        """Largest record that can still be inserted (holes included)."""
        return max(0, self._total_free() - SLOT_SIZE)

    def compact(self) -> None:
        """Defragment the record area. Slot ids never change."""

        header = self._get_header()

        num_slots = header[1]
        page_type, flags, page_lsn = header[4:7]

        # Copy live records out first, then rewrite them from the page end.
        records = self._active_records()

        new_free_end = PAGE_SIZE

        for slot_id, record in records:
            new_free_end -= len(record)
            self.data[new_free_end:new_free_end + len(record)] = record
            self._set_slot(slot_id, new_free_end, len(record))

        # Zero the old gap so stale bytes never survive (clean checksums/files).
        gap_start = HEADER_SIZE + num_slots * SLOT_SIZE
        self.data[gap_start:new_free_end] = bytes(new_free_end - gap_start)

        # Tombstones keep length = 0.
        self._write_header(
            num_slots,
            gap_start,
            new_free_end,
            page_type,
            flags,
            page_lsn,
            0
        )

        self.compute_checksum()

    # ---------------------------------------------------------
    # Checksum operations
    # ---------------------------------------------------------

    def _calc_checksum(self) -> int:
        # Header (without the checksum field) + body.
        crc = zlib.crc32(self.data[:CHECKSUM_OFFSET])
        crc = zlib.crc32(self.data[HEADER_SIZE:], crc)
        return crc & 0xFFFFFFFF

    def compute_checksum(self) -> int:
        checksum = self._calc_checksum()
        struct.pack_into("<I", self.data, CHECKSUM_OFFSET, checksum)
        return checksum

    def verify_checksum(self) -> bool:
        stored = struct.unpack_from("<I", self.data, CHECKSUM_OFFSET)[0]
        return stored == self._calc_checksum()