"""M2: object storage for blobs (food-safety certificates, donation photos, delivery receipts).  Owner: P3

Blobs are chunked into BLOB pages linked by next_page_id, through the buffer pool.
Table records only keep an ObjectRef.
"""
from typing import NamedTuple
from .buffer_pool import BufferPool


class ObjectRef(NamedTuple):
    first_page_id: int
    size: int


class ObjectStore:
    def __init__(self, buffer_pool: BufferPool, file_name: str = "objects.blob"):
        self.bp = buffer_pool
        self.file_name = file_name

    def put(self, data: bytes) -> ObjectRef: raise NotImplementedError
    def get(self, ref: ObjectRef) -> bytes: raise NotImplementedError
    def delete(self, ref: ObjectRef) -> None: raise NotImplementedError
