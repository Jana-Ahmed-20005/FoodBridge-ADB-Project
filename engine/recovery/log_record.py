"""Binary WAL record format for FoodBridge ARIES recovery.

No pickle/JSON is used. Each record is length-delimited and CRC protected.
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import IntEnum
import struct, zlib

MAGIC = b"FBWL"
# magic, total_length, lsn, type, flags, txid, file_id, page_id, prev_lsn, undo_next, payload_len, crc
_HEADER = struct.Struct("<4sI Q B B q i i Q Q I I")

class LogType(IntEnum):
    BEGIN = 1
    UPDATE = 2
    COMMIT = 3
    ABORT = 4
    END = 5
    CLR = 6
    CHECKPOINT = 7

@dataclass(frozen=True)
class LogRecord:
    lsn: int
    type: LogType
    txid: int = 0
    file_id: int = -1
    page_id: int = -1
    prev_lsn: int = 0
    undo_next_lsn: int = 0
    before_image: bytes = b""
    after_image: bytes = b""
    payload: bytes = b""

    def encode(self) -> bytes:
        if self.type in (LogType.UPDATE, LogType.CLR):
            payload = struct.pack("<II", len(self.before_image), len(self.after_image)) + self.before_image + self.after_image
        else:
            payload = bytes(self.payload)
        total = _HEADER.size + len(payload)
        head0 = _HEADER.pack(MAGIC, total, self.lsn, int(self.type), 0, self.txid,
                             self.file_id, self.page_id, self.prev_lsn,
                             self.undo_next_lsn, len(payload), 0)
        crc = zlib.crc32(head0[:-4] + payload) & 0xffffffff
        head = head0[:-4] + struct.pack("<I", crc)
        return head + payload

    @classmethod
    def decode_from(cls, data: bytes, offset: int = 0):
        if len(data) - offset < _HEADER.size:
            raise ValueError("incomplete WAL record header")
        fields = _HEADER.unpack_from(data, offset)
        magic, total, lsn, typ, _flags, txid, file_id, page_id, prev, undo_next, plen, crc = fields
        if magic != MAGIC or total != _HEADER.size + plen or total < _HEADER.size:
            raise ValueError("invalid WAL record header")
        end = offset + total
        if end > len(data):
            raise ValueError("incomplete WAL record payload")
        raw = data[offset:end]
        if zlib.crc32(raw[:_HEADER.size-4] + raw[_HEADER.size:]) & 0xffffffff != crc:
            raise ValueError("WAL checksum mismatch")
        payload = raw[_HEADER.size:]
        try: log_type = LogType(typ)
        except ValueError as exc: raise ValueError(f"unknown WAL record type {typ}") from exc
        before = after = b""
        extra = payload
        if log_type in (LogType.UPDATE, LogType.CLR):
            if len(payload) < 8: raise ValueError("invalid update WAL payload")
            blen, alen = struct.unpack_from("<II", payload, 0)
            if 8 + blen + alen != len(payload): raise ValueError("invalid image lengths in WAL")
            before = payload[8:8+blen]
            after = payload[8+blen:]
            extra = b""
        rec = cls(lsn, log_type, txid, file_id, page_id, prev, undo_next, before, after, extra)
        return rec, end
