"""HNSW ANN vector index for FoodBridge (Bonus - P2).

Adapted from CSAI 302 Lab 9 (vector_search.py) to work with FoodBridge's
VectorRecord, SearchHit, and persistent VectorStore.
"""
import heapq
import math
import random

import numpy as np

from .exact_search import SearchHit


def _normalize(vec):
    norm = float(np.linalg.norm(vec))
    return vec if norm == 0.0 else vec / norm


class HNSWIndex:
    def __init__(self, dim, *, M=12, ef_construction=80, metric="cosine", seed=0, rebuild_threshold=0.3):
        if dim <= 0 or M < 2:
            raise ValueError("dim must be > 0 and M must be >= 2")
        if metric not in ("cosine", "euclidean"):
            raise ValueError(f"Unsupported metric: {metric!r}")

        self.dim = dim
        self.M = M
        self.M0 = 2 * M
        self.ef_construction = ef_construction
        self.metric = metric
        self.seed = seed
        self.rebuild_threshold = rebuild_threshold
        self.level_mult = 1.0 / math.log(M)
        self._reset()

    def _reset(self):
        self.rng = random.Random(self.seed)
        self.data = np.empty((0, self.dim), dtype=np.float32)
        self.count = 0
        self.levels = []
        self.graph = []
        self.entry = None
        self.distance_count = 0
        self._node_to_id = []
        self._id_to_node = {}
        self._meta = {}
        self._raw = {}
        self._deleted = set()

    def __len__(self):
        return len(self._id_to_node)

    @property
    def active_count(self):
        return len(self._id_to_node)

    @property
    def tombstone_count(self):
        return len(self._deleted)

    def _prep(self, vector):
        arr = np.asarray(list(vector), dtype=np.float32)
        if arr.ndim != 1 or arr.shape[0] != self.dim:
            raise ValueError(f"Expected vector of dim {self.dim}, got {arr.shape}")
        if not np.all(np.isfinite(arr)):
            raise ValueError("Vector must contain finite numbers")
        return arr

    def _dist(self, query, ids):
        self.distance_count += len(ids)
        if self.metric == "cosine":
            return 1.0 - (self.data[ids] @ query)
        diff = self.data[ids] - query
        return np.sqrt(np.sum(diff * diff, axis=1))

    def _search_layer(self, query, entries, ef, layer):
        visited = set(entries)
        dists = self._dist(query, entries)
        cands = list(zip(dists.tolist(), entries))
        heapq.heapify(cands)
        results = [(-d, i) for d, i in cands]
        heapq.heapify(results)
        while len(results) > ef:
            heapq.heappop(results)

        while cands:
            dist, node = heapq.heappop(cands)
            if dist > -results[0][0]:
                break
            fresh = [n for n in self.graph[layer].get(node, ()) if n not in visited]
            if not fresh:
                continue
            visited.update(fresh)
            for d, n in zip(self._dist(query, fresh).tolist(), fresh):
                if len(results) < ef or d < -results[0][0]:
                    heapq.heappush(cands, (d, n))
                    heapq.heappush(results, (-d, n))
                    if len(results) > ef:
                        heapq.heappop(results)
        return sorted((-d, i) for d, i in results)

    def _select_neighbors(self, candidates, m):
        if len(candidates) <= m:
            return [cid for _, cid in candidates]
        ids = [cid for _, cid in candidates]
        vecs = self.data[ids]
        self.distance_count += len(ids) * len(ids)

        if self.metric == "cosine":
            sim = (vecs @ vecs.T).tolist()
            closer = lambda i, j, d: sim[i][j] > 1.0 - d
        else:
            diff = vecs[:, None, :] - vecs[None, :, :]
            pw = np.sqrt(np.sum(diff * diff, axis=2)).tolist()
            closer = lambda i, j, d: pw[i][j] < d

        kept, skipped = [], []
        for i, (dist, _) in enumerate(candidates):
            if len(kept) >= m:
                break
            if any(closer(i, j, dist) for j in kept):
                skipped.append(i)
            else:
                kept.append(i)
        for i in skipped:
            if len(kept) >= m:
                break
            kept.append(i)
        return [ids[i] for i in kept]

    def add(self, record_id, vector, metadata=None):
        if record_id in self._id_to_node:
            return self.update(record_id, vector, metadata=metadata)

        raw = self._prep(vector)
        stored = _normalize(raw) if self.metric == "cosine" else raw
        node = self.count

        if self.count == len(self.data):
            grown = np.empty((max(16, 2 * len(self.data)), self.dim), dtype=np.float32)
            grown[: self.count] = self.data[: self.count]
            self.data = grown

        self.data[node] = stored
        self.count += 1
        self._node_to_id.append(record_id)
        self._id_to_node[record_id] = node
        self._meta[record_id] = dict(metadata) if metadata else {}
        self._raw[record_id] = raw

        level = int(-math.log(max(1e-12, 1.0 - self.rng.random())) * self.level_mult)
        self.levels.append(level)
        while len(self.graph) <= level:
            self.graph.append({})
        for layer in range(level + 1):
            self.graph[layer][node] = []

        if self.entry is None:
            self.entry = node
            return node

        top = self.levels[self.entry]
        entries = [self.entry]
        for layer in range(top, level, -1):
            entries = [self._search_layer(stored, entries, 1, layer)[0][1]]

        for layer in range(min(level, top), -1, -1):
            found = self._search_layer(stored, entries, self.ef_construction, layer)
            limit = self.M0 if layer == 0 else self.M
            nbrs = self._select_neighbors(found, self.M)
            self.graph[layer][node] = nbrs
            for n in nbrs:
                links = self.graph[layer][n]
                links.append(node)
                if len(links) > limit:
                    d = self._dist(self.data[n], links)
                    order = sorted(zip(d.tolist(), links))
                    self.graph[layer][n] = self._select_neighbors(order, limit)
            entries = [i for _, i in found]

        if level > top:
            self.entry = node
        return node

    def insert(self, record):
        return self.add(record.record_id, record.vector, metadata=record.metadata)

    def delete(self, record_id, *, auto_rebuild=True):
        node = self._id_to_node.pop(record_id, None)
        if node is None:
            return False
        self._deleted.add(node)
        self._meta.pop(record_id, None)
        self._raw.pop(record_id, None)
        if auto_rebuild and self.count and len(self._deleted) / self.count > self.rebuild_threshold:
            self.rebuild()
        return True

    def update(self, record_id, vector, metadata=None):
        old_meta = self._meta.get(record_id, {})
        self.delete(record_id, auto_rebuild=False)
        node = self.add(record_id, vector, metadata=old_meta if metadata is None else metadata)
        if self.count and len(self._deleted) / self.count > self.rebuild_threshold:
            self.rebuild()
        return node

    def rebuild(self):
        items = [(rid, vec.copy(), dict(self._meta.get(rid, {}))) for rid, vec in self._raw.items()]
        self._reset()
        for rid, vec, meta in items:
            self.add(rid, vec, metadata=meta)

    def build_from_records(self, records):
        for rec in records:
            self.insert(rec)
        return self

    def build_from_store(self, vector_store):
        self._reset()
        for sid, vec in vector_store.iter_vectors():
            self.add(sid, vec)
        return self

    def search(self, query, k=5, *, ef=50, filter_fn=None):
        if k <= 0:
            raise ValueError("k must be positive")
        if self.entry is None or not self._id_to_node:
            return []

        raw_q = self._prep(query)
        q = _normalize(raw_q) if self.metric == "cosine" else raw_q
        entries = [self.entry]
        for layer in range(self.levels[self.entry], 0, -1):
            entries = [self._search_layer(q, entries, 1, layer)[0][1]]

        search_ef = max(ef, k)
        if self._deleted or filter_fn is not None:
            search_ef = min(self.count, max(search_ef * 3, k + len(self._deleted)))

        hits = []
        for dist, node in self._search_layer(q, entries, search_ef, 0):
            if node in self._deleted:
                continue
            rid = self._node_to_id[node]
            meta = self._meta.get(rid, {})
            if filter_fn is not None and not filter_fn(meta):
                continue
            score = (1.0 - float(dist)) if self.metric == "cosine" else float(dist)
            hits.append(SearchHit(record_id=rid, score=score, metadata=meta))
            if len(hits) >= k:
                break
        return hits

    def layer_sizes(self):
        return [len(layer) for layer in self.graph]

    def memory_bytes_estimate(self):
        vec_bytes = int(self.data[: self.count].nbytes)
        edge_count = sum(len(links) for layer in self.graph for links in layer.values())
        return vec_bytes + edge_count * 8
