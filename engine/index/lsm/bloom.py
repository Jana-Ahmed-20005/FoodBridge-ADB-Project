"""Bloom filter for SSTables. No false negatives allowed.  Owner: P2"""


class BloomFilter:
    def __init__(self, num_bits: int, num_hashes: int):
        self.num_bits = num_bits
        self.num_hashes = num_hashes
        self.bits = bytearray((num_bits + 7) // 8)

    def add(self, key) -> None: raise NotImplementedError
    def might_contain(self, key) -> bool: raise NotImplementedError
    def to_bytes(self) -> bytes: raise NotImplementedError

    @classmethod
    def from_bytes(cls, data: bytes) -> "BloomFilter": raise NotImplementedError
