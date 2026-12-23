"""Bloom filter: a small bit array that answers "is this key maybe in the file?"

Owner: P2
"""
import hashlib
import math
import struct

_HEADER = "<IB"   # num_bits, num_hashes


class BloomFilter:
    def __init__(self, num_bits: int, num_hashes: int):
        if num_bits < 1 or num_hashes < 1:
            raise ValueError("A Bloom filter needs at least one bit and one hash")
        self.num_bits = num_bits
        self.num_hashes = num_hashes
        self.bits = bytearray((num_bits + 7) // 8)

    @classmethod
    def for_capacity(cls, expected_items: int, fp_rate: float = 0.01) -> "BloomFilter":
        n = max(1, expected_items)
        m = math.ceil(-n * math.log(fp_rate) / (math.log(2) ** 2))
        k = max(1, round(m / n * math.log(2)))
        return cls(m, min(k, 255))

    def add(self, key: bytes) -> None:
        for pos in self._positions(key):
            self.bits[pos >> 3] |= 1 << (pos & 7)

    def might_contain(self, key: bytes) -> bool:
        return all(self.bits[pos >> 3] & (1 << (pos & 7)) for pos in self._positions(key))

    def to_bytes(self) -> bytes:
        return struct.pack(_HEADER, self.num_bits, self.num_hashes) + bytes(self.bits)

    @classmethod
    def from_bytes(cls, data: bytes) -> "BloomFilter":
        num_bits, num_hashes = struct.unpack_from(_HEADER, data, 0)
        bf = cls(num_bits, num_hashes)
        body = data[struct.calcsize(_HEADER):]
        if len(body) != len(bf.bits):
            raise ValueError("Bloom filter data has the wrong length")
        bf.bits = bytearray(body)
        return bf

    def _positions(self, key: bytes):
        digest = hashlib.blake2b(key, digest_size=16).digest()
        h1, h2 = struct.unpack("<QQ", digest)
        h2 |= 1   # an even h2 could keep hitting the same few positions
        for i in range(self.num_hashes):
            yield (h1 + i * h2) % self.num_bits
