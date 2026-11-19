"""Tests for the replacement policies (M1, P2)."""
import pytest

from engine.storage.replacer import (ClockReplacer, FIFOReplacer, LRUReplacer,
                                     make_replacer)


def loaded(replacer, frames):
    """Access frames in order and unpin them all."""
    for f in frames:
        replacer.record_access(f)
    for f in frames:
        replacer.set_evictable(f, True)
    return replacer


@pytest.mark.parametrize("cls", [LRUReplacer, FIFOReplacer, ClockReplacer])
def test_nothing_to_evict_when_empty(cls):
    assert cls().evict() is None


@pytest.mark.parametrize("cls", [LRUReplacer, FIFOReplacer, ClockReplacer])
def test_pinned_frames_are_never_evicted(cls):
    r = cls()
    for f in (0, 1, 2):
        r.record_access(f)          # accessed = pinned until set_evictable(True)
    assert r.evict() is None
    assert r.size() == 0

    r.set_evictable(1, True)
    assert r.evict() == 1
    assert r.evict() is None


@pytest.mark.parametrize("cls", [LRUReplacer, FIFOReplacer, ClockReplacer])
def test_removed_frame_is_forgotten(cls):
    r = loaded(cls(), [0, 1, 2])
    r.remove(0)
    r.remove(99)                    # unknown frame: no error
    assert sorted([r.evict(), r.evict()]) == [1, 2]
    assert r.evict() is None


@pytest.mark.parametrize("cls", [LRUReplacer, FIFOReplacer, ClockReplacer])
def test_every_evictable_frame_comes_out_exactly_once(cls):
    r = loaded(cls(), list(range(10)))
    out = [r.evict() for _ in range(10)]
    assert sorted(out) == list(range(10))
    assert r.evict() is None


def test_lru_evicts_least_recently_used():
    r = loaded(LRUReplacer(), [0, 1, 2])
    r.record_access(0)              # 0 becomes the most recent
    r.set_evictable(0, True)
    assert [r.evict(), r.evict(), r.evict()] == [1, 2, 0]


def test_fifo_ignores_later_accesses():
    r = loaded(FIFOReplacer(), [0, 1, 2])
    r.record_access(0)              # FIFO doesn't care
    r.set_evictable(0, True)
    assert [r.evict(), r.evict(), r.evict()] == [0, 1, 2]


def test_lru_and_fifo_disagree_on_a_hot_page():
    """The scenario the M1 benchmark is about: one page used over and over."""
    lru, fifo = LRUReplacer(), FIFOReplacer()
    for r in (lru, fifo):
        loaded(r, [0, 1, 2])
        r.record_access(0)
        r.set_evictable(0, True)
    assert lru.evict() == 1         # keeps the hot page
    assert fifo.evict() == 0        # throws the hot page out


def test_clock_gives_a_second_chance():
    r = loaded(ClockReplacer(), [0, 1, 2])
    # All reference bits are set. The first sweep clears them, so the hand
    # comes back around and takes frame 0.
    assert r.evict() == 0
    # Frame 1 is used again: its bit is set, so 2 goes before it.
    r.record_access(1)
    r.set_evictable(1, True)
    assert r.evict() == 2
    assert r.evict() == 1


def test_clock_skips_pinned_frames():
    r = loaded(ClockReplacer(), [0, 1, 2])
    r.set_evictable(0, False)
    assert r.evict() in (1, 2)
    assert r.evict() in (1, 2)
    assert r.evict() is None


def test_make_replacer():
    assert isinstance(make_replacer("LRU"), LRUReplacer)
    assert isinstance(make_replacer("fifo"), FIFOReplacer)
    assert isinstance(make_replacer("clock"), ClockReplacer)
    with pytest.raises(ValueError):
        make_replacer("random")
