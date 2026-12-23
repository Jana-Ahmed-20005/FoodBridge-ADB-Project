from engine.storage.page import Page, PageType
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.recovery.aries import BufferPoolPageIO
import pytest

def test_page_lsn_roundtrip_and_checksum():
    p = Page(7, PageType.HEAP)
    assert p.page_lsn == 0
    p.set_page_lsn(123456)
    assert p.page_lsn == 123456
    assert p.verify_checksum()
    with pytest.raises(ValueError): p.set_page_lsn(-1)
    with pytest.raises(ValueError): p.set_page_lsn(1.5)

def test_buffer_pool_page_io_writes_image_and_lsn(tmp_path):
    dm = DiskManager(str(tmp_path)); bp = BufferPool(dm, 2)
    p = bp.new_page( dm.open_file("pages.db"), PageType.HEAP)
    fid, pid = dm.open_file("pages.db"), p.page_id
    p.insert_record(b"old")
    before = bytes(p.data)
    p.insert_record(b"new")
    after = bytes(p.data)
    bp.unpin_page(fid, pid, True)
    io = BufferPoolPageIO(bp)
    io.write_page(fid, pid, after, 88)
    assert io.fetch_page(fid, pid).page_lsn == 88
    page = bp.fetch_page(fid, pid)
    assert page.verify_checksum() and page.get_record(1) == b"new"
    bp.unpin_page(fid, pid, False)
    dm.close()
