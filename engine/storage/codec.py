"""M2: encryption hook.  Owner: P3

DiskManager calls encode() before writing and decode() after reading.
SECURITY: never hard-code keys. Read from the FOODBRIDGE_KEY environment variable.
"""
import os
from abc import ABC, abstractmethod


class PageCodec(ABC):
    @abstractmethod
    def encode(self, page_bytes: bytes) -> bytes: ...

    @abstractmethod
    def decode(self, page_bytes: bytes) -> bytes: ...


class NoOpCodec(PageCodec):
    def encode(self, page_bytes): return page_bytes
    def decode(self, page_bytes): return page_bytes


class AESCodec(PageCodec):
    """AES-CTR keeps the page size unchanged. Nonce can be derived from (file_id, page_id)."""
    def __init__(self, key: bytes | None = None):
        key_hex = os.environ.get("FOODBRIDGE_KEY")
        if key is None and key_hex is None:
            raise RuntimeError("Set FOODBRIDGE_KEY (hex) in the environment; never commit keys.")
        self.key = key or bytes.fromhex(key_hex)

    def encode(self, page_bytes): raise NotImplementedError
    def decode(self, page_bytes): raise NotImplementedError
