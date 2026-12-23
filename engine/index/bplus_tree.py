"""B+ Tree whose nodes are pages in the buffer pool.  Owner: P1

Every node is one page of the index file ``<name>.idx`` fetched through the
buffer pool (page 1 = meta page, the rest = nodes).

Node layout (one record in slot 0 of a slotted page):

    leaf      : n(H) next_leaf(I)  | n x [key  rid(I,H)]
    internal  : n(H) child0(I)     | n x [key  rid(I,H)  child(I)]

Internal keys are composite entries (key, RID) and ``keys[i]`` is the smallest
entry of ``children[i + 1]``; descent uses ``bisect_right``.

Duplicates: every entry is the composite (key, RID), so entries are unique and
thousands of donations with the same category_id are no problem.

Order: derived from the page size. A node splits when its serialized size would
exceed one page (MAX_NODE_BYTES); for INT keys that is ~290 entries per leaf.

Delete: removes the entry from its leaf, no merge/redistribute (documented
limitation, same as many production systems). Empty leaves stay in the chain.

Meta page: root_page_id (changes after a root split), key type description.

Key types: "INT", "FLOAT", "BOOL", "VARCHAR" (or ColumnType values). A composite
index is declared with a list/tuple ("INT", "VARCHAR") or "INT,VARCHAR" and its
keys are tuples. VARCHAR keys are limited to MAX_KEY_BYTES bytes (UTF-8).
"""
import bisect
import math
import struct
from typing import Iterator

from ..storage.buffer_pool import BufferPool
from ..storage.page import Page, PageType, PAGE_SIZE, HEADER_SIZE, SLOT_SIZE
from ..storage.heap_file import RID

MAX_NODE_BYTES = PAGE_SIZE - HEADER_SIZE - SLOT_SIZE   # one record per page
MAX_KEY_BYTES = 256
META_PAGE_ID = 1

_NO_PAGE = 0xFFFFFFFF
_MIN_RID = (-1, -1)            # sorts before every real RID
_NODE_HEADER = struct.Struct("<HI")
_RID = struct.Struct("<IH")
_META_MAGIC = b"BPTR"
_META_VERSION = 1

_ALIASES = {
    "INT": "INT", "INTEGER": "INT",
    "FLOAT": "FLOAT", "DOUBLE": "FLOAT",
    "BOOL": "BOOL", "BOOLEAN": "BOOL",
    "VARCHAR": "VARCHAR", "STR": "VARCHAR", "STRING": "VARCHAR", "TEXT": "VARCHAR",
}
_FIXED_CODE = {"INT": "q", "FLOAT": "d", "BOOL": "?"}


class _Node:
    __slots__ = ("leaf", "keys", "children", "next")

    def __init__(self, leaf, keys=None, children=None, next_leaf=None):
        self.leaf = leaf
        self.keys = keys if keys is not None else []          # entries (key, rid)
        self.children = children if children is not None else []
        self.next = next_leaf


def _canonical_type(t) -> str:
    name = getattr(t, "value", t)
    try:
        return _ALIASES[str(name).strip().upper()]
    except KeyError:
        raise ValueError(f"Unsupported key type: {t!r}") from None


class BPlusTree:
    def __init__(self, name: str, buffer_pool: BufferPool, key_type):
        self.name = name
        self.bp = buffer_pool

        if isinstance(key_type, (list, tuple)):
            parts, self.composite = list(key_type), True
        elif isinstance(key_type, str) and "," in key_type:
            parts, self.composite = key_type.split(","), True
        else:
            parts, self.composite = [key_type], False

        self.types = tuple(_canonical_type(p) for p in parts)
        self.key_type = ",".join(self.types)

        # Fast path: all key parts fixed-size -> struct-based (de)serialization.
        self._fixed = all(t in _FIXED_CODE for t in self.types)
        if self._fixed:
            codes = "".join(_FIXED_CODE[t] for t in self.types)
            self._leaf_struct = struct.Struct("<" + codes + "IH")
            self._int_struct = struct.Struct("<" + codes + "IHI")

        self.file_id = self.bp.disk.open_file(f"{name}.idx")
        self.root_page_id: int | None = None

        if self.bp.disk.num_pages(self.file_id) <= 1:
            self._create()
        else:
            self._load()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def insert(self, key, rid) -> bool:
        """Insert (key, rid). Returns False if that exact pair already exists."""
        entry = self._make_entry(key, rid)

        path = []
        pid = self.root_page_id
        node = self._read(pid)
        while not node.leaf:
            idx = bisect.bisect_right(node.keys, entry)
            path.append((pid, node, idx))
            pid = node.children[idx]
            node = self._read(pid)

        i = bisect.bisect_left(node.keys, entry)
        if i < len(node.keys) and node.keys[i] == entry:
            return False
        node.keys.insert(i, entry)

        data = self._serialize(node)
        if len(data) <= MAX_NODE_BYTES:
            self._put(pid, data)
            return True

        left_pid = pid
        sep, right_pid = self._split_leaf(left_pid, node)

        while path:
            parent_pid, parent, idx = path.pop()
            parent.keys.insert(idx, sep)
            parent.children.insert(idx + 1, right_pid)
            data = self._serialize(parent)
            if len(data) <= MAX_NODE_BYTES:
                self._put(parent_pid, data)
                return True
            left_pid = parent_pid
            sep, right_pid = self._split_internal(left_pid, parent)

        # The root itself split: grow the tree by one level.
        new_root = _Node(False, [sep], [left_pid, right_pid])
        self.root_page_id = self._alloc(new_root, PageType.BTREE_INTERNAL)
        self._write_meta()
        return True

    def search(self, key) -> list:
        """All RIDs stored under `key`, in RID order."""
        k = self._norm_key(key)
        out = []
        for entry_key, rid in self._iter_from((k, _MIN_RID)):
            if entry_key != k:
                break
            out.append(RID(*rid))
        return out

    def range_search(self, lo, hi) -> Iterator:
        """RIDs with lo <= key <= hi in key order. lo/hi may be None (open)."""
        for _, rid in self.range_entries(lo, hi):
            yield RID(*rid)

    def range_entries(self, lo, hi) -> Iterator:
        """Like range_search but yields (key, RID)."""
        lo_k = None if lo is None else self._norm_key(lo)
        hi_k = None if hi is None else self._norm_key(hi)
        if lo_k is not None and hi_k is not None and lo_k > hi_k:
            return
        start = None if lo_k is None else (lo_k, _MIN_RID)
        for entry_key, rid in self._iter_from(start):
            if hi_k is not None and entry_key > hi_k:
                return
            yield entry_key, RID(*rid)

    def delete(self, key, rid) -> bool:
        """Remove (key, rid) from its leaf. No merging. Returns True if found."""
        entry = self._make_entry(key, rid)
        pid, node = self._find_leaf(entry)
        i = bisect.bisect_left(node.keys, entry)
        if i >= len(node.keys) or node.keys[i] != entry:
            return False
        del node.keys[i]
        self._put(pid, self._serialize(node))
        return True

    def bulk_load(self, items, fill: float = 0.9) -> None:
        """Build the tree bottom-up from (key, rid) pairs sorted and unique.

        Only allowed on an empty tree. Much faster than repeated insert().
        """
        root = self._read(self.root_page_id)
        if not root.leaf or root.keys:
            raise ValueError("bulk_load requires an empty tree")

        budget = int(MAX_NODE_BYTES * min(max(fill, 0.3), 1.0)) - _NODE_HEADER.size
        entries = [self._make_entry(k, r) for k, r in items]
        for a, b in zip(entries, entries[1:]):
            if not a < b:
                raise ValueError("bulk_load items must be sorted by (key, rid) and unique")
        if not entries:
            return

        # 1) Leaves, packed by byte size.
        chunks, cur, used = [], [], 0
        for e in entries:
            size = self._entry_size(e)
            if cur and used + size > budget:
                chunks.append(cur)
                cur, used = [], 0
            cur.append(e)
            used += size
        chunks.append(cur)

        pids = [self.root_page_id]                   # reuse the empty root page
        for _ in chunks[1:]:
            pids.append(self._alloc(_Node(True), PageType.BTREE_LEAF))
        for i, chunk in enumerate(chunks):
            nxt = pids[i + 1] if i + 1 < len(pids) else None
            self._put(pids[i], self._serialize(_Node(True, chunk, next_leaf=nxt)))

        # 2) Internal levels. level = [(smallest entry in subtree, page_id)]
        level = [(chunk[0], pid) for chunk, pid in zip(chunks, pids)]
        while len(level) > 1:
            groups, cur, used = [], [], 0
            for item in level:
                size = self._entry_size(item[0]) + 4 if cur else 0
                if cur and used + size > budget:
                    groups.append(cur)
                    cur, used = [], 0
                    size = 0
                cur.append(item)
                used += size
            groups.append(cur)
            if len(groups) > 1 and len(groups[-1]) == 1:     # no single-child parent
                groups[-1].insert(0, groups[-2].pop())
            level = []
            for group in groups:
                node = _Node(False, [e for e, _ in group[1:]], [p for _, p in group])
                level.append((group[0][0], self._alloc(node, PageType.BTREE_INTERNAL)))

        self.root_page_id = level[0][1]
        self._write_meta()

    def flush(self) -> None:
        self.bp.flush_all()

    # ---- stats ----

    def height(self) -> int:
        h, node = 1, self._read(self.root_page_id)
        while not node.leaf:
            h += 1
            node = self._read(node.children[0])
        return h

    def leaf_count(self) -> int:
        node = self._read(self._leftmost_leaf_pid())
        n = 1
        while node.next is not None:
            node = self._read(node.next)
            n += 1
        return n

    def num_pages(self) -> int:
        """Pages used by the index file (meta page included)."""
        return self.bp.disk.num_pages(self.file_id) - 1

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def _find_leaf(self, entry):
        pid = self.root_page_id
        node = self._read(pid)
        while not node.leaf:
            pid = node.children[bisect.bisect_right(node.keys, entry)]
            node = self._read(pid)
        return pid, node

    def _leftmost_leaf_pid(self) -> int:
        pid = self.root_page_id
        node = self._read(pid)
        while not node.leaf:
            pid = node.children[0]
            node = self._read(pid)
        return pid

    def _iter_from(self, entry):
        """Yield entries >= `entry` in order (None = from the start), via the leaf chain."""
        if entry is None:
            node = self._read(self._leftmost_leaf_pid())
            i = 0
        else:
            _, node = self._find_leaf(entry)
            i = bisect.bisect_left(node.keys, entry)
        while True:
            keys = node.keys
            while i < len(keys):
                yield keys[i]
                i += 1
            if node.next is None:
                return
            node = self._read(node.next)
            i = 0

    # ------------------------------------------------------------------
    # Splits
    # ------------------------------------------------------------------

    def _balanced_cut(self, sizes) -> int:
        """Index where the cumulative size first reaches half the total."""
        total, acc = sum(sizes), 0
        for i, s in enumerate(sizes):
            acc += s
            if acc * 2 >= total:
                return i
        return len(sizes) - 1

    def _split_leaf(self, pid, node):
        sizes = [self._entry_size(e) for e in node.keys]
        cut = min(max(self._balanced_cut(sizes) + 1, 1), len(sizes) - 1)

        right = _Node(True, node.keys[cut:], next_leaf=node.next)
        node.keys = node.keys[:cut]

        right_pid = self._alloc(right, PageType.BTREE_LEAF)
        node.next = right_pid
        self._put(pid, self._serialize(node))
        return right.keys[0], right_pid                 # separator is copied up

    def _split_internal(self, pid, node):
        sizes = [self._entry_size(e) + 4 for e in node.keys]
        mid = min(max(self._balanced_cut(sizes), 1), len(sizes) - 2)

        sep = node.keys[mid]                            # separator is pushed up
        right = _Node(False, node.keys[mid + 1:], node.children[mid + 1:])
        node.keys = node.keys[:mid]
        node.children = node.children[:mid + 1]

        right_pid = self._alloc(right, PageType.BTREE_INTERNAL)
        self._put(pid, self._serialize(node))
        return sep, right_pid

    # ------------------------------------------------------------------
    # Page I/O (always fetch -> use -> unpin, so no page stays pinned)
    # ------------------------------------------------------------------

    def _read(self, pid) -> _Node:
        page = self.bp.fetch_page(self.file_id, pid)
        try:
            ptype = page.page_type
            record = page.get_record(0)
        finally:
            self.bp.unpin_page(self.file_id, pid, False)
        if ptype == PageType.BTREE_LEAF:
            return self._deserialize(record, leaf=True)
        if ptype == PageType.BTREE_INTERNAL:
            return self._deserialize(record, leaf=False)
        raise ValueError(f"Page {pid} of {self.name}.idx is not a B+ tree node ({ptype!r})")

    def _put(self, pid, data: bytes) -> None:
        page = self.bp.fetch_page(self.file_id, pid)
        try:
            if page.num_slots == 0:
                page.insert_record(data)
            elif not page.update_record(0, data):
                raise RuntimeError("B+ tree node does not fit in its page")
        finally:
            self.bp.unpin_page(self.file_id, pid, True)

    def _alloc(self, node: _Node, ptype: PageType) -> int:
        page = self.bp.new_page(self.file_id)
        pid = page.page_id
        try:
            page.set_page_type(ptype)
            page.insert_record(self._serialize(node))
        finally:
            self.bp.unpin_page(self.file_id, pid, True)
        return pid

    # ------------------------------------------------------------------
    # Meta page
    # ------------------------------------------------------------------

    def _create(self) -> None:
        page = self.bp.new_page(self.file_id)
        if page.page_id != META_PAGE_ID:
            self.bp.unpin_page(self.file_id, page.page_id, False)
            raise RuntimeError("meta page must be the first page of the index file")
        page.set_page_type(PageType.META)
        self.root_page_id = 0                       # placeholder until root exists
        page.insert_record(self._meta_bytes())
        self.bp.unpin_page(self.file_id, META_PAGE_ID, True)

        self.root_page_id = self._alloc(_Node(True), PageType.BTREE_LEAF)
        self._write_meta()

    def _meta_bytes(self) -> bytes:
        desc = self.key_type.encode("ascii")
        return (struct.pack("<4sHIH", _META_MAGIC, _META_VERSION, self.root_page_id, len(desc))
                + desc)

    def _write_meta(self) -> None:
        self._put(META_PAGE_ID, self._meta_bytes())

    def _load(self) -> None:
        page = self.bp.fetch_page(self.file_id, META_PAGE_ID)
        try:
            ptype = page.page_type
            record = page.get_record(0)
        finally:
            self.bp.unpin_page(self.file_id, META_PAGE_ID, False)
        if ptype != PageType.META:
            raise ValueError(f"{self.name}.idx is not a B+ tree index file")
        magic, version, root, dlen = struct.unpack_from("<4sHIH", record, 0)
        if magic != _META_MAGIC or version != _META_VERSION:
            raise ValueError(f"{self.name}.idx has an unknown meta page")
        stored = record[12:12 + dlen].decode("ascii")
        if stored != self.key_type:
            raise ValueError(
                f"{self.name}.idx was built with key type {stored}, not {self.key_type}")
        self.root_page_id = root

    # ------------------------------------------------------------------
    # Keys and (de)serialization
    # ------------------------------------------------------------------

    def _norm_one(self, t, v):
        if t == "INT":
            if isinstance(v, bool) or not isinstance(v, int):
                raise TypeError("INT key must be an integer")
            if not -(2 ** 63) <= v < 2 ** 63:
                raise ValueError("INT key out of range")
            return v
        if t == "FLOAT":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise TypeError("FLOAT key must be a number")
            v = float(v)
            if math.isnan(v):
                raise ValueError("NaN cannot be used as a key")
            return v
        if t == "BOOL":
            if not isinstance(v, bool):
                raise TypeError("BOOL key must be a boolean")
            return v
        if not isinstance(v, str):
            raise TypeError("VARCHAR key must be a string")
        if len(v.encode("utf-8")) > MAX_KEY_BYTES:
            raise ValueError(f"VARCHAR key longer than {MAX_KEY_BYTES} bytes")
        return v

    def _norm_key(self, key):
        if not self.composite:
            return self._norm_one(self.types[0], key)
        if not isinstance(key, (tuple, list)) or len(key) != len(self.types):
            raise TypeError(f"composite key must be a tuple of {len(self.types)} values")
        return tuple(self._norm_one(t, v) for t, v in zip(self.types, key))

    def _make_entry(self, key, rid):
        try:
            page_id, slot = int(rid[0]), int(rid[1])
        except (TypeError, IndexError, ValueError):
            raise TypeError("rid must be a (page_id, slot_id) pair") from None
        if not (0 <= page_id < 2 ** 32 and 0 <= slot < 2 ** 16):
            raise ValueError("rid out of range")
        return (self._norm_key(key), (page_id, slot))

    def _flat(self, entry):
        key, rid = entry
        comps = key if self.composite else (key,)
        return (*comps, *rid)

    def _unflat(self, tup):
        n = len(self.types)
        key = tuple(tup[:n]) if self.composite else tup[0]
        return (key, (tup[n], tup[n + 1]))

    def _enc_entry(self, entry) -> bytes:
        key, rid = entry
        comps = key if self.composite else (key,)
        out = bytearray()
        for t, c in zip(self.types, comps):
            if t == "INT":
                out += struct.pack("<q", c)
            elif t == "FLOAT":
                out += struct.pack("<d", c)
            elif t == "BOOL":
                out += struct.pack("<?", c)
            else:
                b = c.encode("utf-8")
                out += struct.pack("<H", len(b)) + b
        out += _RID.pack(*rid)
        return bytes(out)

    def _dec_entry(self, buf, off):
        comps = []
        for t in self.types:
            if t == "INT":
                comps.append(struct.unpack_from("<q", buf, off)[0]); off += 8
            elif t == "FLOAT":
                comps.append(struct.unpack_from("<d", buf, off)[0]); off += 8
            elif t == "BOOL":
                comps.append(struct.unpack_from("<?", buf, off)[0]); off += 1
            else:
                (n,) = struct.unpack_from("<H", buf, off); off += 2
                comps.append(bytes(buf[off:off + n]).decode("utf-8")); off += n
        rid = _RID.unpack_from(buf, off); off += _RID.size
        key = tuple(comps) if self.composite else comps[0]
        return (key, rid), off

    def _entry_size(self, entry) -> int:
        if self._fixed:
            return self._leaf_struct.size
        return len(self._enc_entry(entry))

    def _serialize(self, node: _Node) -> bytes:
        n = len(node.keys)
        if node.leaf:
            nxt = _NO_PAGE if node.next is None else node.next
            head = _NODE_HEADER.pack(n, nxt)
            if self._fixed:
                pack = self._leaf_struct.pack
                return head + b"".join(pack(*self._flat(e)) for e in node.keys)
            return head + b"".join(self._enc_entry(e) for e in node.keys)

        head = _NODE_HEADER.pack(n, node.children[0])
        if self._fixed:
            pack = self._int_struct.pack
            return head + b"".join(
                pack(*self._flat(e), c) for e, c in zip(node.keys, node.children[1:]))
        return head + b"".join(
            self._enc_entry(e) + struct.pack("<I", c)
            for e, c in zip(node.keys, node.children[1:]))

    def _deserialize(self, record, leaf: bool) -> _Node:
        n, first = _NODE_HEADER.unpack_from(record, 0)
        off = _NODE_HEADER.size
        if self._fixed:
            if leaf:
                body = memoryview(record)[off:off + n * self._leaf_struct.size]
                keys = [self._unflat(t) for t in self._leaf_struct.iter_unpack(body)]
                return _Node(True, keys, next_leaf=None if first == _NO_PAGE else first)
            body = memoryview(record)[off:off + n * self._int_struct.size]
            keys, children = [], [first]
            k = len(self.types) + 2
            for t in self._int_struct.iter_unpack(body):
                keys.append(self._unflat(t[:k]))
                children.append(t[k])
            return _Node(False, keys, children)

        keys, children = [], [first]
        for _ in range(n):
            entry, off = self._dec_entry(record, off)
            keys.append(entry)
            if not leaf:
                children.append(struct.unpack_from("<I", record, off)[0])
                off += 4
        if leaf:
            return _Node(True, keys, next_leaf=None if first == _NO_PAGE else first)
        return _Node(False, keys, children)
