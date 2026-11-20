"""Tests for the page codecs."""
import pytest

from engine.storage.codec import AESGCMCodec, CodecError, NoOpCodec
from engine.storage.page import PAGE_SIZE


def test_noop_codec_roundtrip():
    codec = NoOpCodec()
    page = b"FoodBridge".ljust(PAGE_SIZE, b".")
    assert codec.encode(page) == page
    assert codec.decode(page) == page
    assert codec.overhead == 0


def test_aes_gcm_codec_roundtrip_and_envelope_size():
    codec = AESGCMCodec(bytes(range(32)))
    page = b"FoodBridge donation data".ljust(PAGE_SIZE, b".")
    aad = b"file-uuid-and-page-id"
    encoded = codec.encode(page, aad)
    assert len(encoded) == PAGE_SIZE + 32
    assert encoded.startswith(b"FBG1")
    assert codec.decode(encoded, aad) == page


def test_aes_gcm_uses_a_fresh_nonce_for_each_write():
    codec = AESGCMCodec(bytes(range(32)))
    page = bytes(PAGE_SIZE)
    first = codec.encode(page, b"same-page")
    second = codec.encode(page, b"same-page")
    assert first != second
    assert first[4:16] != second[4:16]


def test_aes_gcm_rejects_tampered_data_and_wrong_aad():
    codec = AESGCMCodec(bytes(range(32)))
    encoded = bytearray(codec.encode(bytes(PAGE_SIZE), b"correct-aad"))
    encoded[40] ^= 1
    with pytest.raises(CodecError):
        codec.decode(encoded, b"correct-aad")

    untouched = codec.encode(bytes(PAGE_SIZE), b"correct-aad")
    with pytest.raises(CodecError):
        codec.decode(untouched, b"wrong-aad")


def test_aes_gcm_rejects_invalid_envelope():
    codec = AESGCMCodec(bytes(range(32)))
    with pytest.raises(CodecError):
        codec.decode(b"not-an-encrypted-page")


def test_aes_gcm_rejects_invalid_key_size():
    with pytest.raises(ValueError, match="AES key"):
        AESGCMCodec(b"short")
