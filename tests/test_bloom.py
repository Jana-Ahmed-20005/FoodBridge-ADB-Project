"""Tests for the Bloom filter (M2, P2)."""
from engine.index.lsm.bloom import BloomFilter


def keys(n, prefix="k"):
    return [f"{prefix}{i}".encode() for i in range(n)]


def test_no_false_negatives():
    bf = BloomFilter.for_capacity(10_000)
    for k in keys(10_000):
        bf.add(k)
    assert all(bf.might_contain(k) for k in keys(10_000))


def test_false_positive_rate_is_close_to_target():
    bf = BloomFilter.for_capacity(10_000, fp_rate=0.01)
    for k in keys(10_000):
        bf.add(k)
    false_positives = sum(bf.might_contain(k) for k in keys(20_000, prefix="other"))
    assert false_positives / 20_000 < 0.02      # target 1%, allow some noise


def test_empty_filter_says_no():
    bf = BloomFilter.for_capacity(100)
    assert not any(bf.might_contain(k) for k in keys(100))


def test_sizing():
    bf = BloomFilter.for_capacity(1000, fp_rate=0.01)
    assert 9_000 < bf.num_bits < 10_500          # ~9.6 bits per key
    assert bf.num_hashes == 7


def test_roundtrip_through_bytes():
    bf = BloomFilter.for_capacity(500)
    for k in keys(500):
        bf.add(k)
    copy = BloomFilter.from_bytes(bf.to_bytes())
    assert (copy.num_bits, copy.num_hashes) == (bf.num_bits, bf.num_hashes)
    assert all(copy.might_contain(k) for k in keys(500))


def test_hashing_is_stable_across_instances():
    a, b = BloomFilter(1024, 5), BloomFilter(1024, 5)
    a.add(b"S-17")
    b.add(b"S-17")
    assert a.bits == b.bits
