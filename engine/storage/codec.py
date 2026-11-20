"""Page codecs used by DiskManager.

The DiskManager stores logical 4096-byte pages. A codec transforms each page
when it is written and restores it when it is read. AES-GCM uses a fresh nonce
for every write and authenticates the file UUID + page ID supplied as AAD.
"""
from __future__ import annotations

import hashlib
import os
from abc import ABC, abstractmethod

MODE_NONE = 0
MODE_AES_GCM = 1
_AES_GCM_MAGIC = b"FBG1"
_NONCE_SIZE = 12
_TAG_SIZE = 16


class CodecError(Exception):
    """Encoded page is malformed or failed authentication."""


class PageCodec(ABC):
    mode = MODE_NONE
    overhead = 0

    @abstractmethod
    def encode(self, page_bytes: bytes, aad: bytes = b"") -> bytes:
        raise NotImplementedError

    @abstractmethod
    def decode(self, stored_bytes: bytes, aad: bytes = b"") -> bytes:
        raise NotImplementedError

    def key_id(self) -> bytes:
        """Eight-byte key identifier stored in the plain file header."""
        return bytes(8)


class NoOpCodec(PageCodec):
    """Pass pages through unchanged (useful for tests and unencrypted mode)."""

    def encode(self, page_bytes: bytes, aad: bytes = b"") -> bytes:
        return bytes(page_bytes)

    def decode(self, stored_bytes: bytes, aad: bytes = b"") -> bytes:
        return bytes(stored_bytes)


class AESGCMCodec(PageCodec):
    """AES-256-GCM page encryption with a 32-byte physical-page overhead.

    Set FOODBRIDGE_KEY to a hex-encoded 16-, 24-, or 32-byte AES key, or pass
    the key directly (the latter is useful in tests). Never store the key in
    the database file or commit it to source control.
    """

    mode = MODE_AES_GCM
    overhead = len(_AES_GCM_MAGIC) + _NONCE_SIZE + _TAG_SIZE

    def __init__(self, key: bytes | None = None):
        key_hex = os.environ.get("FOODBRIDGE_KEY")
        if key is None:
            if not key_hex:
                raise RuntimeError("Set FOODBRIDGE_KEY (hex) before enabling AES-GCM")
            try:
                key = bytes.fromhex(key_hex)
            except ValueError as exc:
                raise ValueError("FOODBRIDGE_KEY must be a valid hex string") from exc

        if len(key) not in (16, 24, 32):
            raise ValueError("AES key must be 16, 24, or 32 bytes")

        try:
            from cryptography.exceptions import InvalidTag
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as exc:
            raise RuntimeError("Install dependencies with: pip install -r requirements.txt") from exc

        self._aes = AESGCM(bytes(key))
        self._key_id = hashlib.sha256(bytes(key)).digest()[:8]
        self._invalid_tag = InvalidTag

    def key_id(self) -> bytes:
        return self._key_id

    def encode(self, page_bytes: bytes, aad: bytes = b"") -> bytes:
        nonce = os.urandom(_NONCE_SIZE)  # fresh nonce on every page write
        ciphertext_and_tag = self._aes.encrypt(nonce, bytes(page_bytes), aad)
        return _AES_GCM_MAGIC + nonce + ciphertext_and_tag

    def decode(self, stored_bytes: bytes, aad: bytes = b"") -> bytes:
        raw = bytes(stored_bytes)
        min_size = len(_AES_GCM_MAGIC) + _NONCE_SIZE + _TAG_SIZE
        if len(raw) < min_size or raw[:4] != _AES_GCM_MAGIC:
            raise CodecError("Invalid AES-GCM page envelope")
        nonce = raw[4:4 + _NONCE_SIZE]
        ciphertext_and_tag = raw[4 + _NONCE_SIZE:]
        try:
            return self._aes.decrypt(nonce, ciphertext_and_tag, aad)
        except (self._invalid_tag, ValueError) as exc:
            raise CodecError("AES-GCM authentication failed") from exc


# Keep the old class name available for any earlier code importing it.
AESCodec = AESGCMCodec
