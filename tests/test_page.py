import pytest

from engine.storage.page import (
    Page,
    PageType,
    PageFullError,
    PAGE_SIZE,
    HEADER_SIZE,
)


def test_page_initialization():
    page = Page(1)

    assert len(page.data) == PAGE_SIZE
    assert page.page_id == 1
    assert page.free_space() == PAGE_SIZE - HEADER_SIZE - 4
    assert page.verify_checksum()


def test_page_type():
    page = Page(1, PageType.HEAP)

    header = page._get_header()

    assert header[4] == PageType.HEAP
    assert page.page_type == PageType.HEAP


def test_insert_record():
    page = Page(1)

    slot1 = page.insert_record(b"Rice")
    slot2 = page.insert_record(b"Bread")

    assert slot1 == 0
    assert slot2 == 1

    assert page.get_record(slot1) == b"Rice"
    assert page.get_record(slot2) == b"Bread"

    assert page.verify_checksum()


def test_delete_record():
    page = Page(1)

    slot1 = page.insert_record(b"Rice")
    slot2 = page.insert_record(b"Bread")

    page.delete_record(slot1)

    with pytest.raises(KeyError):
        page.get_record(slot1)

    assert page.get_record(slot2) == b"Bread"
    assert page.verify_checksum()


def test_delete_twice_fails():
    page = Page(1)
    slot = page.insert_record(b"Rice")
    page.delete_record(slot)

    with pytest.raises(KeyError):
        page.delete_record(slot)


def test_delete_keeps_slot_ids():
    page = Page(1)

    slot0 = page.insert_record(b"Apple")
    slot1 = page.insert_record(b"Banana")
    slot2 = page.insert_record(b"Orange")

    page.delete_record(slot1)

    new_slot = page.insert_record(b"Grapes")

    assert slot0 == 0
    assert slot1 == 1
    assert slot2 == 2
    assert new_slot == 3

    assert page.get_record(slot0) == b"Apple"
    assert page.get_record(slot2) == b"Orange"
    assert page.get_record(new_slot) == b"Grapes"


def test_update_record_smaller():
    page = Page(1)

    slot = page.insert_record(b"Long record")

    result = page.update_record(slot, b"Short")

    assert result is True
    assert page.get_record(slot) == b"Short"
    assert page.verify_checksum()


def test_update_record_larger():
    page = Page(1)

    slot = page.insert_record(b"Rice")

    result = page.update_record(slot, b"Rice and vegetables")

    assert result is True
    assert page.get_record(slot) == b"Rice and vegetables"
    assert page.verify_checksum()


def test_update_keeps_slot_id_and_neighbours():
    page = Page(1)

    s0 = page.insert_record(b"aaaa")
    s1 = page.insert_record(b"bbbb")
    s2 = page.insert_record(b"cccc")

    assert page.update_record(s1, b"b" * 100) is True

    assert page.get_record(s0) == b"aaaa"
    assert page.get_record(s1) == b"b" * 100
    assert page.get_record(s2) == b"cccc"
    assert page.verify_checksum()


def test_update_record_not_enough_space():
    page = Page(1)

    slot = page.insert_record(b"Rice")

    huge_record = b"x" * PAGE_SIZE

    result = page.update_record(slot, huge_record)

    assert result is False
    assert page.get_record(slot) == b"Rice"


def test_failed_update_leaves_page_untouched():
    page = Page(1)

    s0 = page.insert_record(b"a" * 2000)
    s1 = page.insert_record(b"b" * 2000)
    before = bytes(page.data)

    assert page.update_record(s0, b"z" * 3000) is False

    assert bytes(page.data) == before
    assert page.get_record(s0) == b"a" * 2000
    assert page.get_record(s1) == b"b" * 2000
    assert page.verify_checksum()


def test_update_deleted_record_fails():
    page = Page(1)
    slot = page.insert_record(b"Rice")
    page.delete_record(slot)

    with pytest.raises(KeyError):
        page.update_record(slot, b"Bread")


def test_compact():
    page = Page(1)

    slot0 = page.insert_record(b"Apple")
    slot1 = page.insert_record(b"Banana")
    slot2 = page.insert_record(b"Orange")

    page.delete_record(slot1)

    page.compact()

    assert page.get_record(slot0) == b"Apple"
    assert page.get_record(slot2) == b"Orange"

    with pytest.raises(KeyError):
        page.get_record(slot1)

    assert page.verify_checksum()


def test_compact_reclaims_contiguous_space():
    page = Page(1)

    slots = [page.insert_record(b"x" * 100) for _ in range(10)]
    page.delete_record(slots[3])
    page.delete_record(slots[7])

    free_start, free_end = page._get_header()[2:4]
    before = free_end - free_start

    page.compact()

    free_start, free_end = page._get_header()[2:4]
    assert free_end - free_start == before + 200
    assert page.num_slots == 10


def test_free_space():
    page = Page(1)

    initial_space = page.free_space()

    page.insert_record(b"Hello")

    assert page.free_space() == initial_space - len(b"Hello") - 4


def test_free_space_grows_after_delete():
    page = Page(1)

    slot = page.insert_record(b"x" * 500)
    after_insert = page.free_space()

    page.delete_record(slot)

    assert page.free_space() == after_insert + 500


def test_page_full():
    page = Page(1)

    with pytest.raises(PageFullError):
        page.insert_record(b"x" * PAGE_SIZE)


def test_fill_delete_and_reuse_space():
    page = Page(1)

    slots = []
    while True:
        try:
            slots.append(page.insert_record(b"r" * 100))
        except PageFullError:
            break

    assert len(slots) > 30

    with pytest.raises(PageFullError):
        page.insert_record(b"r" * 100)

    # Free every second record, then the page must accept new data again
    # (this forces a lazy compaction because the holes are not contiguous).
    for s in slots[::2]:
        page.delete_record(s)

    new_slots = []
    for i in range(len(slots[::2]) - 1):
        new_slots.append(page.insert_record(bytes([i % 250 + 1]) * 100))

    for s in slots[1::2]:
        assert page.get_record(s) == b"r" * 100

    for i, s in enumerate(new_slots):
        assert page.get_record(s) == bytes([i % 250 + 1]) * 100

    assert page.verify_checksum()


def test_insert_needing_compaction_keeps_slot_ids():
    page = Page(1)

    a = page.insert_record(b"a" * 1500)
    b = page.insert_record(b"b" * 1500)
    c = page.insert_record(b"c" * 900)

    page.delete_record(a)  # hole at the end of the page is not contiguous

    d = page.insert_record(b"d" * 1400)  # needs compaction

    assert page.get_record(b) == b"b" * 1500
    assert page.get_record(c) == b"c" * 900
    assert page.get_record(d) == b"d" * 1400
    assert (a, b, c, d) == (0, 1, 2, 3)
    assert page.verify_checksum()


def test_checksum_detects_corruption():
    page = Page(1)

    slot = page.insert_record(b"Hello")

    assert page.verify_checksum()

    offset, length = page._get_slot(slot)

    page.data[offset] ^= 1

    assert not page.verify_checksum()


def test_checksum_detects_header_corruption():
    page = Page(1)
    page.insert_record(b"Hello")

    assert page.verify_checksum()

    page.data[4] ^= 1  # num_slots

    assert not page.verify_checksum()


def test_roundtrip_from_bytes():
    page = Page(7, PageType.BTREE_LEAF)
    s0 = page.insert_record(b"Rice")
    s1 = page.insert_record(b"Bread")
    page.delete_record(s0)

    raw = bytes(page.data)  # what the disk would store
    loaded = Page(7, data=bytearray(raw))

    assert loaded.verify_checksum()
    assert loaded.page_type == PageType.BTREE_LEAF
    assert loaded.get_record(s1) == b"Bread"

    with pytest.raises(KeyError):
        loaded.get_record(s0)

    assert bytes(loaded.data) == raw


def test_page_shares_buffer_with_caller():
    frame = bytearray(PAGE_SIZE)
    page = Page(3, PageType.HEAP, data=frame)  # all zeros -> formatted

    slot = page.insert_record(b"Rice")

    # The buffer pool frame must see the change (no hidden copy).
    assert page.data is frame
    assert Page(3, data=frame).get_record(slot) == b"Rice"


def test_zero_page_is_initialised():
    page = Page(5, PageType.COLUMN, data=bytearray(PAGE_SIZE))

    assert page.page_type == PageType.COLUMN
    assert page.num_slots == 0
    assert page.free_space() == PAGE_SIZE - HEADER_SIZE - 4
    assert page.verify_checksum()


def test_wrong_size_data_rejected():
    with pytest.raises(ValueError):
        Page(1, data=bytearray(100))


def test_records_iterator_skips_tombstones():
    page = Page(1)
    s0 = page.insert_record(b"a")
    s1 = page.insert_record(b"b")
    s2 = page.insert_record(b"c")
    page.delete_record(s1)

    assert list(page.records()) == [(s0, b"a"), (s2, b"c")]


def test_invalid_slot():
    page = Page(1)

    with pytest.raises(IndexError):
        page.get_record(0)

    page.insert_record(b"x")

    with pytest.raises(IndexError):
        page.get_record(-1)


def test_empty_record():
    page = Page(1)

    with pytest.raises(ValueError):
        page.insert_record(b"")


def test_invalid_record_type():
    page = Page(1)

    with pytest.raises(TypeError):
        page.insert_record("Hello")


def test_set_page_type():
    page = Page(1)
    page.insert_record(b"x")

    page.set_page_type(PageType.BTREE_LEAF)

    assert page.page_type == PageType.BTREE_LEAF
    assert page.get_record(0) == b"x"
    assert page.verify_checksum()

