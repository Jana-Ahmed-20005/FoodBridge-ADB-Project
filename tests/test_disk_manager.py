"""Tests for the disk manager (M1, P2)."""
import pytest

import struct

from engine.storage.buffer_pool import BufferPool
from engine.storage.codec import AESGCMCodec, PageCodec
from engine.storage.disk_manager import (DiskError, DiskManager, MAX_FREE_PAGES,
                                         PageAuthError)
from engine.storage.page import PAGE_SIZE


def page_of(byte_value: int) -> bytes:
    return bytes([byte_value]) * PAGE_SIZE


def test_new_file_has_only_the_header_page(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("donations.tbl")
        assert dm.num_pages(fid) == 1
        assert dm.data_page_ids(fid) == []


def test_write_then_read_back(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("donations.tbl")
        pid = dm.allocate_page(fid)
        dm.write_page(fid, pid, page_of(7))
        assert dm.read_page(fid, pid) == bytearray(page_of(7))


def test_allocated_page_starts_as_zeros(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        pid = dm.allocate_page(fid)
        assert dm.read_page(fid, pid) == bytearray(PAGE_SIZE)


def test_page_ids_start_at_one_and_grow(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        assert [dm.allocate_page(fid) for _ in range(3)] == [1, 2, 3]
        assert dm.num_pages(fid) == 4


def test_data_survives_reopen(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        for i in range(5):
            pid = dm.allocate_page(fid)
            dm.write_page(fid, pid, page_of(i))

    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        assert dm.num_pages(fid) == 6
        for i in range(5):
            assert dm.read_page(fid, i + 1) == bytearray(page_of(i))


def test_freed_page_is_reused_before_file_grows(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        a, b, c = (dm.allocate_page(fid) for _ in range(3))
        dm.deallocate_page(fid, b)
        assert dm.data_page_ids(fid) == [a, c]
        assert dm.allocate_page(fid) == b
        assert dm.num_pages(fid) == 4


def test_free_list_survives_reopen(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        for _ in range(3):
            dm.allocate_page(fid)
        dm.deallocate_page(fid, 2)

    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        assert dm.allocate_page(fid) == 2


def test_reused_page_is_zeroed(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        pid = dm.allocate_page(fid)
        dm.write_page(fid, pid, page_of(9))
        dm.deallocate_page(fid, pid)
        assert dm.allocate_page(fid) == pid
        assert dm.read_page(fid, pid) == bytearray(PAGE_SIZE)


def test_double_free_is_rejected(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        pid = dm.allocate_page(fid)
        dm.deallocate_page(fid, pid)
        with pytest.raises(DiskError):
            dm.deallocate_page(fid, pid)


def test_full_free_list_does_not_break_anything(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        ids = [dm.allocate_page(fid) for _ in range(MAX_FREE_PAGES + 5)]
        for pid in ids:
            dm.deallocate_page(fid, pid)   # the last few are simply not tracked
        assert dm.allocate_page(fid) in ids


def test_invalid_page_ids(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        dm.allocate_page(fid)
        with pytest.raises(DiskError):
            dm.read_page(fid, 0)            # header page is off limits
        with pytest.raises(DiskError):
            dm.read_page(fid, 5)            # doesn't exist yet
        with pytest.raises(DiskError):
            dm.write_page(fid, -1, page_of(1))


def test_wrong_page_size_rejected(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        pid = dm.allocate_page(fid)
        with pytest.raises(DiskError):
            dm.write_page(fid, pid, b"too short")


def test_same_name_gives_same_file_id(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        assert dm.open_file("a.tbl") == dm.open_file("a.tbl")
        assert dm.open_file("a.tbl") != dm.open_file("b.tbl")


def test_unknown_file_id(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        with pytest.raises(DiskError):
            dm.allocate_page(42)


def test_file_names_cannot_escape_the_data_dir(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        for bad in ["../evil.tbl", "sub/dir.tbl", "", ".."]:
            with pytest.raises(DiskError):
                dm.open_file(bad)


def test_foreign_file_is_rejected(tmp_path):
    (tmp_path / "notes.txt").write_bytes(b"hello" * 1000)
    with DiskManager(str(tmp_path)) as dm:
        with pytest.raises(DiskError):
            dm.open_file("notes.txt")


def test_io_counters(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        pid = dm.allocate_page(fid)          # zero-fill counts as one write
        dm.write_page(fid, pid, page_of(1))
        dm.read_page(fid, pid)
        dm.read_page(fid, pid)
        assert (dm.disk_reads, dm.disk_writes) == (2, 2)
        dm.reset_stats()
        assert (dm.disk_reads, dm.disk_writes) == (0, 0)


class XorCodec(PageCodec):
    """Toy 'encryption' just to prove the hook is called on every page."""
    mode = 7
    overhead = 0

    def encode(self, page_bytes, aad):
        return bytes(b ^ 0x5A for b in page_bytes)

    def decode(self, stored_bytes, aad):
        return bytes(b ^ 0x5A for b in stored_bytes)


def test_codec_is_applied_on_disk_but_transparent_to_callers(tmp_path):
    plain = b"rice dairy bread ".ljust(PAGE_SIZE, b".")
    with DiskManager(str(tmp_path), codec=XorCodec()) as dm:
        fid = dm.open_file("secret.tbl")
        pid = dm.allocate_page(fid)
        dm.write_page(fid, pid, plain)
        assert dm.read_page(fid, pid) == bytearray(plain)

    raw = (tmp_path / "secret.tbl").read_bytes()
    assert b"rice dairy" not in raw


# ---------------------------------------------------------------------------
# AES-GCM: logical pages stay 4096 bytes, physical slots become 4128 bytes
# ---------------------------------------------------------------------------

KEY = bytes(range(32))
PHYSICAL = PAGE_SIZE + 32
PLAIN = b"Dairy 20kg WH-CAI-01 ".ljust(PAGE_SIZE, b".")


def gcm():
    return AESGCMCodec(KEY)


def offset(page_id, physical=PHYSICAL):
    return PAGE_SIZE + (page_id - 1) * physical


def test_unencrypted_files_keep_4096_byte_slots(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        fid = dm.open_file("t.tbl")
        for _ in range(3):
            dm.allocate_page(fid)
        assert dm.physical_page_size(fid) == PAGE_SIZE
        assert not dm.is_encrypted(fid)
    assert (tmp_path / "t.tbl").stat().st_size == 4 * PAGE_SIZE


def test_encrypted_files_use_4128_byte_slots(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        for _ in range(3):
            dm.allocate_page(fid)
        assert dm.physical_page_size(fid) == PHYSICAL
        assert dm.is_encrypted(fid)
    # header page (4096, never encrypted) + 3 encrypted slots
    assert (tmp_path / "t.tbl").stat().st_size == PAGE_SIZE + 3 * PHYSICAL


def test_encrypted_roundtrip_hides_data_and_survives_reopen(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        pids = [dm.allocate_page(fid) for _ in range(5)]
        for pid in pids:
            dm.write_page(fid, pid, PLAIN)
            assert len(dm.read_page(fid, pid)) == PAGE_SIZE

    assert b"Dairy 20kg" not in (tmp_path / "t.tbl").read_bytes()

    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        for pid in pids:
            assert dm.read_page(fid, pid) == bytearray(PLAIN)


def test_each_page_lands_at_its_own_offset(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        for _ in range(3):
            dm.allocate_page(fid)
    raw = (tmp_path / "t.tbl").read_bytes()
    for pid in (1, 2, 3):
        assert raw[offset(pid):offset(pid) + 4] == b"FBG1"


def test_tampered_page_is_detected(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        pid = dm.allocate_page(fid)
        dm.write_page(fid, pid, PLAIN)

    path = tmp_path / "t.tbl"
    raw = bytearray(path.read_bytes())
    raw[offset(pid) + 500] ^= 1
    path.write_bytes(raw)

    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        with pytest.raises(PageAuthError):
            dm.read_page(fid, pid)


def test_moving_an_encrypted_page_is_detected(tmp_path):
    """Copy the bytes of page 1 over page 2: both are valid GCM envelopes,
    but page 1's tag is bound to position 1."""
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        p1, p2 = dm.allocate_page(fid), dm.allocate_page(fid)
        dm.write_page(fid, p1, PLAIN)

    path = tmp_path / "t.tbl"
    raw = bytearray(path.read_bytes())
    raw[offset(p2):offset(p2) + PHYSICAL] = raw[offset(p1):offset(p1) + PHYSICAL]
    path.write_bytes(raw)

    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        assert dm.read_page(fid, p1) == bytearray(PLAIN)
        with pytest.raises(PageAuthError):
            dm.read_page(fid, p2)


def test_copying_a_page_into_another_file_is_detected(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        a, b = dm.open_file("a.tbl"), dm.open_file("b.tbl")
        pa, pb = dm.allocate_page(a), dm.allocate_page(b)
        dm.write_page(a, pa, PLAIN)

    raw_a = (tmp_path / "a.tbl").read_bytes()
    raw_b = bytearray((tmp_path / "b.tbl").read_bytes())
    raw_b[offset(pb):offset(pb) + PHYSICAL] = raw_a[offset(pa):offset(pa) + PHYSICAL]
    (tmp_path / "b.tbl").write_bytes(raw_b)

    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        with pytest.raises(PageAuthError):
            dm.read_page(dm.open_file("b.tbl"), pb)


def test_encrypted_file_needs_the_codec(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        dm.allocate_page(dm.open_file("t.tbl"))
    with DiskManager(str(tmp_path)) as dm:
        with pytest.raises(DiskError, match="encoding mode"):
            dm.open_file("t.tbl")


def test_plain_file_is_not_opened_as_encrypted(tmp_path):
    """The other direction: otherwise editing the plain header could switch
    encryption off for a file."""
    with DiskManager(str(tmp_path)) as dm:
        dm.allocate_page(dm.open_file("t.tbl"))
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        with pytest.raises(DiskError, match="encoding mode"):
            dm.open_file("t.tbl")


def test_wrong_key_is_reported_when_the_file_is_opened(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        dm.allocate_page(dm.open_file("t.tbl"))
    with DiskManager(str(tmp_path), codec=AESGCMCodec(bytes(32))) as dm:
        with pytest.raises(DiskError, match="different key"):
            dm.open_file("t.tbl")


def test_corrupt_header_is_detected(tmp_path):
    with DiskManager(str(tmp_path)) as dm:
        dm.allocate_page(dm.open_file("t.tbl"))
    path = tmp_path / "t.tbl"
    raw = bytearray(path.read_bytes())
    raw[37] ^= 0xFF                         # inside page_count
    path.write_bytes(raw)
    with DiskManager(str(tmp_path)) as dm:
        with pytest.raises(DiskError, match="corrupt"):
            dm.open_file("t.tbl")


def test_old_format_files_are_rejected_clearly(tmp_path):
    header = bytearray(PAGE_SIZE)
    struct.pack_into("<4sHIH", header, 0, b"FBDB", 1, 1, 0)   # a format-1 header
    (tmp_path / "old.tbl").write_bytes(header)
    with DiskManager(str(tmp_path)) as dm:
        with pytest.raises(DiskError, match="format 1"):
            dm.open_file("old.tbl")


def test_file_uuid_is_stable_across_reopen(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        pid = dm.allocate_page(fid)
        dm.write_page(fid, pid, PLAIN)
        dm.open_file("zzz.tbl")             # a different open order next time

    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        dm.open_file("zzz.tbl")             # now t.tbl gets a different file_id
        fid = dm.open_file("t.tbl")
        assert dm.read_page(fid, pid) == bytearray(PLAIN)


def test_buffer_pool_works_unchanged_on_encrypted_files(tmp_path):
    dm = DiskManager(str(tmp_path), codec=gcm())
    fid = dm.open_file("donations.tbl")
    bp = BufferPool(dm, 2)
    pids = []
    for i in range(6):
        page = bp.new_page(fid)
        page.insert_record(f"donation {i}".encode())
        pids.append(page.page_id)
        bp.unpin_page(fid, page.page_id, is_dirty=True)
    bp.flush_all()
    dm.close()

    dm = DiskManager(str(tmp_path), codec=gcm())
    fid = dm.open_file("donations.tbl")
    bp = BufferPool(dm, 2)
    for i, pid in enumerate(pids):
        with bp.page(fid, pid) as page:
            assert page.get_record(0) == f"donation {i}".encode()
    dm.close()


def test_free_list_reuse_works_with_encryption(tmp_path):
    with DiskManager(str(tmp_path), codec=gcm()) as dm:
        fid = dm.open_file("t.tbl")
        a, b = dm.allocate_page(fid), dm.allocate_page(fid)
        dm.write_page(fid, a, PLAIN)
        dm.deallocate_page(fid, a)
        assert dm.allocate_page(fid) == a
        assert dm.read_page(fid, a) == bytearray(PAGE_SIZE)
