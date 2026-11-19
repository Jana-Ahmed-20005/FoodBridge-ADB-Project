"""Tests for the disk manager (M1, P2)."""
import pytest

from engine.storage.disk_manager import DiskError, DiskManager, MAX_FREE_PAGES
from engine.storage.codec import PageCodec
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
    def encode(self, page_bytes):
        return bytes(b ^ 0x5A for b in page_bytes)

    def decode(self, page_bytes):
        return bytes(b ^ 0x5A for b in page_bytes)


def test_codec_is_applied_on_disk_but_transparent_to_callers(tmp_path):
    plain = b"rice dairy bread ".ljust(PAGE_SIZE, b".")
    with DiskManager(str(tmp_path), codec=XorCodec()) as dm:
        fid = dm.open_file("secret.tbl")
        pid = dm.allocate_page(fid)
        dm.write_page(fid, pid, plain)
        assert dm.read_page(fid, pid) == bytearray(plain)

    raw = (tmp_path / "secret.tbl").read_bytes()
    assert b"rice dairy" not in raw
