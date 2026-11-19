"""Buffer pool replacement policies.  Owner: P2"""
from abc import ABC, abstractmethod
from collections import OrderedDict, deque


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


class LRUReplacer(Replacer):
    """OrderedDict; access -> move_to_end; evict the first evictable entry."""
    def __init__(self):
        self.order: OrderedDict[int, bool] = OrderedDict()  # frame_id -> evictable

    def record_access(self, frame_id): raise NotImplementedError
    def set_evictable(self, frame_id, evictable): raise NotImplementedError
    def evict(self): raise NotImplementedError
    def remove(self, frame_id): raise NotImplementedError


class FIFOReplacer(Replacer):
    """deque in arrival order; access does NOT change the order."""
    def __init__(self):
        self.queue: deque[int] = deque()
        self.evictable: dict[int, bool] = {}

    def record_access(self, frame_id): raise NotImplementedError
    def set_evictable(self, frame_id, evictable): raise NotImplementedError
    def evict(self): raise NotImplementedError
    def remove(self, frame_id): raise NotImplementedError


class ClockReplacer(Replacer):
    """Optional: reference bit + rotating hand."""
    def record_access(self, frame_id): raise NotImplementedError
    def set_evictable(self, frame_id, evictable): raise NotImplementedError
    def evict(self): raise NotImplementedError
    def remove(self, frame_id): raise NotImplementedError


POLICIES = {"lru": LRUReplacer, "fifo": FIFOReplacer, "clock": ClockReplacer}


def make_replacer(policy: str) -> Replacer:
    return POLICIES[policy.lower()]()
