
"""Object storage for blobs such as certificates, donation photos and receipts.

Blobs are stored in BLOB pages linked by next_page_id. Table records keep
an ObjectRef containing a stable filename, not a process-specific file_id.
"""

from typing import NamedTuple
import struct

from .page import PageType, PAGE_SIZE


class ObjectRef(NamedTuple):
    file_name: str
    first_page_id: int
    size: int


_NEXT = struct.Struct("<i")
_CHUNK = PAGE_SIZE - 24 - 4 - 4


class ObjectStore:
    def __init__(self, buffer_pool, file_name: str = "objects.blob"):
        self.bp = buffer_pool
        self.file_name = file_name
        self.file_id = self.bp.disk.open_file(file_name)

    def put(self, data: bytes) -> ObjectRef:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("data must be bytes")

        data = bytes(data)
        chunks = [
            data[i:i + _CHUNK]
            for i in range(0, len(data), _CHUNK)
        ] or [b""]

        page_ids = []

        for _ in chunks:
            page = self.bp.new_page(self.file_id, PageType.BLOB)
            page_ids.append(page.page_id)
            self.bp.unpin_page(self.file_id, page.page_id, True)

        for i, chunk in enumerate(chunks):
            next_id = page_ids[i + 1] if i + 1 < len(page_ids) else -1

            with self.bp.page(self.file_id, page_ids[i], write=True) as page:
                page.insert_record(_NEXT.pack(next_id) + chunk)

        return ObjectRef(self.file_name, page_ids[0], len(data))

    def _validate_ref(self, ref: ObjectRef) -> None:
        if not isinstance(ref, ObjectRef):
            raise TypeError("ref must be an ObjectRef")

        if ref.file_name != self.file_name:
            raise ValueError("ObjectRef belongs to a different object file")

        if ref.size < 0:
            raise ValueError("ObjectRef size cannot be negative")

    def get(self, ref: ObjectRef) -> bytes:
        self._validate_ref(ref)

        output = bytearray()
        page_id = ref.first_page_id
        seen = set()

        while page_id != -1:
            if page_id in seen:
                raise ValueError("Cycle in object page chain")

            seen.add(page_id)

            with self.bp.page(self.file_id, page_id) as page:
                raw = page.get_record(0)

            if len(raw) < _NEXT.size:
                raise ValueError("Invalid object page")

            next_id = _NEXT.unpack(raw[:4])[0]
            output.extend(raw[4:])
            page_id = next_id

        if len(output) != ref.size:
            raise ValueError("Object chain size does not match ObjectRef")

        return bytes(output)

    def delete(self, ref: ObjectRef) -> None:
        self._validate_ref(ref)

        page_id = ref.first_page_id
        seen = set()

        while page_id != -1:
            if page_id in seen:
                raise ValueError("Cycle in object page chain")

            seen.add(page_id)

            with self.bp.page(self.file_id, page_id) as page:
                next_id = _NEXT.unpack(page.get_record(0)[:4])[0]

            self.bp.delete_page(self.file_id, page_id)
            page_id = next_id
