"""Turning LSM keys and values into bytes and back.

Owner: P2
"""
import struct


def encode(value) -> bytes:
    out = bytearray()
    _encode_into(value, out)
    return bytes(out)


def decode(data: bytes):
    value, end = _decode_at(data, 0)
    if end != len(data):
        raise ValueError("Trailing bytes after encoded value")
    return value


def _encode_into(value, out: bytearray) -> None:
    # bool before int: in Python True is also an int.
    if isinstance(value, bool):
        out += b"?" + struct.pack("<?", value)
    elif isinstance(value, int):
        try:
            out += b"i" + struct.pack("<q", value)
        except struct.error:
            raise ValueError(f"Integer out of 64-bit range: {value}") from None
    elif isinstance(value, float):
        out += b"f" + struct.pack("<d", value)
    elif isinstance(value, str):
        raw = value.encode("utf-8")
        out += b"s" + struct.pack("<I", len(raw)) + raw
    elif isinstance(value, (bytes, bytearray)):
        out += b"b" + struct.pack("<I", len(value)) + bytes(value)
    elif isinstance(value, tuple):
        if len(value) > 0xFFFF:
            raise ValueError("Tuple too long")
        out += b"t" + struct.pack("<H", len(value))
        for item in value:
            _encode_into(item, out)
    else:
        raise TypeError(f"Cannot store values of type {type(value).__name__} in the LSM tree")


def _decode_at(data: bytes, pos: int):
    tag = data[pos:pos + 1]
    pos += 1

    if tag == b"i":
        return struct.unpack_from("<q", data, pos)[0], pos + 8
    if tag == b"f":
        return struct.unpack_from("<d", data, pos)[0], pos + 8
    if tag == b"?":
        return struct.unpack_from("<?", data, pos)[0], pos + 1
    if tag in (b"s", b"b"):
        (length,) = struct.unpack_from("<I", data, pos)
        pos += 4
        raw = bytes(data[pos:pos + length])
        if len(raw) != length:
            raise ValueError("Truncated value")
        return (raw.decode("utf-8") if tag == b"s" else raw), pos + length
    if tag == b"t":
        (count,) = struct.unpack_from("<H", data, pos)
        pos += 2
        items = []
        for _ in range(count):
            item, pos = _decode_at(data, pos)
            items.append(item)
        return tuple(items), pos

    raise ValueError(f"Unknown type tag {tag!r}")
