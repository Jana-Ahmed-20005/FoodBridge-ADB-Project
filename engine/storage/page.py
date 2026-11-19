"""Slotted page format.  Owner: P1

Layout:
| Header (24 B) | Slot directory -> ... free space ... <- Records |

Header: page_id(I) num_slots(H) free_space_start(H) free_space_end(H)
        page_type(B) flags(B) page_lsn(Q, reserved for M4/ARIES) checksum(I)
"""
import struct
from enum import IntEnum

PAGE_SIZE = 4096
HEADER_FORMAT = "<IHHHBBQI"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 24
SLOT_FORMAT = "<HH"                           # (offset, length)
SLOT_SIZE = struct.calcsize(SLOT_FORMAT)


class PageType(IntEnum):
    META = 0
    HEAP = 1
    COLUMN = 2
    BTREE_LEAF = 3
    BTREE_INTERNAL = 4
    BLOB = 5


class Page:
    def __init__(self, page_id: int, page_type: PageType = PageType.HEAP, data: bytearray | None = None):
        self.page_id = page_id
        self.data = data if data is not None else bytearray(PAGE_SIZE)
        if data is None:
            self._init_header(page_type)

    def _init_header(self, page_type: PageType) -> None:
        raise NotImplementedError

    # --- record operations -------------------------------------------------
    def insert_record(self, record: bytes) -> int:
        """Return slot_id, or raise PageFullError."""
        raise NotImplementedError

    def get_record(self, slot_id: int) -> bytes:
        raise NotImplementedError

    def delete_record(self, slot_id: int) -> None:
        """Tombstone: keep the slot, set length = 0."""
        raise NotImplementedError

    def update_record(self, slot_id: int, record: bytes) -> bool:
        """Update in place; return False if it no longer fits."""
        raise NotImplementedError

    def free_space(self) -> int:
        raise NotImplementedError

    def compact(self) -> None:
        """Defragment the record area without changing slot ids."""
        raise NotImplementedError

    # --- integrity ---------------------------------------------------------
    def compute_checksum(self) -> int:
        raise NotImplementedError

    def verify_checksum(self) -> bool:
        raise NotImplementedError


class PageFullError(Exception):
    pass
