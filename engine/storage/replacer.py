"""Replacement policies for the buffer pool.

Owner: P2

A replacer only answers one question: "the pool is full, which frame should I
throw out?" It never touches pages or the disk. The buffer pool tells it:

    record_access(frame)          the frame was just used
    set_evictable(frame, bool)    False while the page is pinned, True after
    evict()                       pick a victim (or None if everything is pinned)
    remove(frame)                 forget the frame completely (page was deleted)

A frame the replacer has never heard of is not a candidate. A frame that was
just accessed starts as NOT evictable, because the buffer pool pins a page in
the same moment it uses it.
"""
from abc import ABC, abstractmethod
from collections import OrderedDict


class Replacer(ABC):
    @abstractmethod
    def record_access(self, frame_id: int) -> None: ...

    @abstractmethod
    def set_evictable(self, frame_id: int, evictable: bool) -> None: ...

    @abstractmethod
    def evict(self) -> int | None:
        """Return an evictable frame id, or None if every frame is pinned."""

    @abstractmethod
    def remove(self, frame_id: int) -> None: ...

    @abstractmethod
    def size(self) -> int:
        """How many frames could be evicted right now."""


class LRUReplacer(Replacer):
    """Least Recently Used: evict the frame that has gone unused the longest.

    The OrderedDict keeps frames from least to most recently used. Every
    access moves the frame to the end, so the front is always the oldest.
    """

    def __init__(self):
        self.order: OrderedDict[int, bool] = OrderedDict()   # frame_id -> evictable

    def record_access(self, frame_id):
        if frame_id in self.order:
            self.order.move_to_end(frame_id)
        else:
            self.order[frame_id] = False

    def set_evictable(self, frame_id, evictable):
        if frame_id in self.order:
            self.order[frame_id] = evictable

    def evict(self):
        # Walk from the oldest; pinned frames are skipped, not moved.
        for frame_id, evictable in self.order.items():
            if evictable:
                del self.order[frame_id]
                return frame_id
        return None

    def remove(self, frame_id):
        self.order.pop(frame_id, None)

    def size(self):
        return sum(self.order.values())


class FIFOReplacer(Replacer):
    """First In, First Out: evict the frame that was loaded first.

    Same structure as LRU, with one difference: a second access does NOT move
    the frame. A page that is used constantly still gets evicted once it is
    the oldest arrival, which is exactly the weakness the benchmark shows.

    (An OrderedDict instead of a deque, so remove() is O(1).)
    """

    def __init__(self):
        self.order: OrderedDict[int, bool] = OrderedDict()   # arrival order

    def record_access(self, frame_id):
        if frame_id not in self.order:
            self.order[frame_id] = False

    def set_evictable(self, frame_id, evictable):
        if frame_id in self.order:
            self.order[frame_id] = evictable

    def evict(self):
        for frame_id, evictable in self.order.items():
            if evictable:
                del self.order[frame_id]
                return frame_id
        return None

    def remove(self, frame_id):
        self.order.pop(frame_id, None)

    def size(self):
        return sum(self.order.values())


class ClockReplacer(Replacer):
    """Clock (second chance): a cheap approximation of LRU.

    Frames sit on a circle with a "referenced" bit. Every access sets the bit.
    To evict, a hand sweeps the circle: if the bit is 1 the frame gets a second
    chance (bit cleared, hand moves on); the first frame found with bit 0 is
    the victim. Real databases (PostgreSQL among them) use variants of this
    because it avoids LRU's bookkeeping on every access.
    """

    def __init__(self):
        self.ring: list[int] = []              # frames in clock order
        self.referenced: dict[int, bool] = {}
        self.evictable: dict[int, bool] = {}
        self.hand = 0

    def record_access(self, frame_id):
        if frame_id not in self.referenced:
            self.ring.append(frame_id)
            self.evictable[frame_id] = False
        self.referenced[frame_id] = True

    def set_evictable(self, frame_id, evictable):
        if frame_id in self.evictable:
            self.evictable[frame_id] = evictable

    def evict(self):
        if not any(self.evictable.values()):
            return None

        # Two full turns are always enough: the first clears reference bits,
        # the second is guaranteed to find an evictable frame with bit 0.
        for _ in range(2 * len(self.ring)):
            frame_id = self.ring[self.hand]
            if self.evictable[frame_id]:
                if self.referenced[frame_id]:
                    self.referenced[frame_id] = False
                else:
                    self._drop(self.hand)
                    return frame_id
            self.hand = (self.hand + 1) % len(self.ring)

        return None   # not reachable, kept for safety

    def remove(self, frame_id):
        if frame_id in self.referenced:
            self._drop(self.ring.index(frame_id))

    def size(self):
        return sum(self.evictable.values())

    def _drop(self, index):
        frame_id = self.ring.pop(index)
        del self.referenced[frame_id]
        del self.evictable[frame_id]
        # Keep the hand pointing at the same "next" frame after the removal.
        if index < self.hand:
            self.hand -= 1
        if self.ring:
            self.hand %= len(self.ring)
        else:
            self.hand = 0


POLICIES = {"lru": LRUReplacer, "fifo": FIFOReplacer, "clock": ClockReplacer}


def make_replacer(policy: str) -> Replacer:
    try:
        return POLICIES[policy.lower()]()
    except KeyError:
        raise ValueError(f"Unknown replacement policy {policy!r}; "
                         f"choose one of {sorted(POLICIES)}") from None
