"""M2: encryption hook.  Owner: P3

DiskManager calls encode() before writing and decode() after reading.
SECURITY: never hard-code keys. Read from the FOODBRIDGE_KEY environment variable.
"""
"""Page codec implementations.

AES-GCM is authenticated but adds a 12-byte nonce and 16-byte tag. Its
encoded envelope is therefore larger than a 4 KB logical page. DiskManager's
current fixed-stride codec hook requires exactly 4096 encoded bytes, so AES-GCM
is available here as a tested codec primitive but cannot be enabled in
DiskManager until the physical page format reserves/stores the envelope.
"""
import os
from abc import ABC, abstractmethod

class PageCodec(ABC):
    @abstractmethod
    def encode(self,page_bytes:bytes)->bytes: ...
    @abstractmethod
    def decode(self,page_bytes:bytes)->bytes: ...

class NoOpCodec(PageCodec):
    def encode(self,page_bytes): return bytes(page_bytes)
    def decode(self,page_bytes): return bytes(page_bytes)

class AESCodec(PageCodec):
    def __init__(self,key:bytes|None=None):
        key_hex=os.environ.get("FOODBRIDGE_KEY")
        if key is None and key_hex is None:
            raise RuntimeError("Set FOODBRIDGE_KEY (hex); never commit keys.")
        self.key=key if key is not None else bytes.fromhex(key_hex)
        if len(self.key) not in (16,24,32): raise ValueError("AES key must be 16, 24, or 32 bytes")
        try: from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as e: raise RuntimeError("Install cryptography to use AES-GCM") from e
        self._aes=AESGCM(self.key)

    def encode(self,page_bytes):
        nonce=os.urandom(12)
        return b"FBG1"+nonce+self._aes.encrypt(nonce,bytes(page_bytes),b"FoodBridgePageV1")

    def decode(self,page_bytes):
        raw=bytes(page_bytes)
        if len(raw)<32 or raw[:4]!=b"FBG1": raise ValueError("Invalid AES-GCM page envelope")
        return self._aes.decrypt(raw[4:16],raw[16:],b"FoodBridgePageV1")