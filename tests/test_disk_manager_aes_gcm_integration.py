"""End-to-end AES-GCM tests through DiskManager (not just the codec)."""
import pytest

from engine.storage.codec import AESGCMCodec
from engine.storage.disk_manager import DiskManager, DiskError, PageAuthError
from engine.storage.page import PAGE_SIZE


KEY = bytes(range(32))
WRONG_KEY = bytes(reversed(range(32)))
PAGE = b"FoodBridge confidential donation record".ljust(PAGE_SIZE, b".")


def test_disk_manager_encrypts_and_recovers_page_after_restart(tmp_path):
    with DiskManager(str(tmp_path), codec=AESGCMCodec(KEY)) as dm:
        file_id = dm.open_file("encrypted.tbl")
        page_id = dm.allocate_page(file_id)
        dm.write_page(file_id, page_id, PAGE)

    # Confirm that the plaintext is not present in the physical file.
    raw = (tmp_path / "encrypted.tbl").read_bytes()
    assert b"confidential donation record" not in raw
    assert len(raw) == PAGE_SIZE + PAGE_SIZE + 32  # header + one encrypted page
    assert raw[PAGE_SIZE:PAGE_SIZE + 4] == b"FBG1"

    # Same key: reopen and read the original logical 4096-byte page.
    with DiskManager(str(tmp_path), codec=AESGCMCodec(KEY)) as dm:
        file_id = dm.open_file("encrypted.tbl")
        assert dm.read_page(file_id, page_id) == bytearray(PAGE)


def test_disk_manager_rejects_wrong_key(tmp_path):
    with DiskManager(str(tmp_path), codec=AESGCMCodec(KEY)) as dm:
        file_id = dm.open_file("encrypted.tbl")
        page_id = dm.allocate_page(file_id)
        dm.write_page(file_id, page_id, PAGE)

    with DiskManager(str(tmp_path), codec=AESGCMCodec(WRONG_KEY)) as dm:
        with pytest.raises(DiskError, match="different key"):
            dm.open_file("encrypted.tbl")


def test_disk_manager_rejects_tampered_ciphertext(tmp_path):
    with DiskManager(str(tmp_path), codec=AESGCMCodec(KEY)) as dm:
        file_id = dm.open_file("encrypted.tbl")
        page_id = dm.allocate_page(file_id)
        dm.write_page(file_id, page_id, PAGE)

    path = tmp_path / "encrypted.tbl"
    raw = bytearray(path.read_bytes())
    # Header is 4096 bytes; each AES-GCM physical page is 4128 bytes.
    raw[PAGE_SIZE + 40] ^= 0x01
    path.write_bytes(raw)

    with DiskManager(str(tmp_path), codec=AESGCMCodec(KEY)) as dm:
        file_id = dm.open_file("encrypted.tbl")
        with pytest.raises(PageAuthError):
            dm.read_page(file_id, page_id)
