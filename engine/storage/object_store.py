"""M2: object storage for blobs (food-safety certificates, donation photos, delivery receipts).  Owner: P3

Blobs are chunked into BLOB pages linked by next_page_id, through the buffer pool.
Table records only keep an ObjectRef.
"""
from typing import NamedTuple
import struct
from .page import PageType, PAGE_SIZE

class ObjectRef(NamedTuple):
    file_id:int
    first_page_id:int
    size:int

_NEXT=struct.Struct("<i")
_CHUNK=PAGE_SIZE-24-4-4

class ObjectStore:
    def __init__(self,buffer_pool,file_name:str="objects.blob"):
        self.bp=buffer_pool; self.file_name=file_name
        self.file_id=self.bp.disk.open_file(file_name)

    def put(self,data:bytes)->ObjectRef:
        if not isinstance(data,(bytes,bytearray)): raise TypeError("data must be bytes")
        data=bytes(data)
        chunks=[data[i:i+_CHUNK] for i in range(0,len(data),_CHUNK)] or [b""]
        ids=[]
        for _ in chunks:
            p=self.bp.new_page(self.file_id,PageType.BLOB); ids.append(p.page_id)
            self.bp.unpin_page(self.file_id,p.page_id,True)
        for i,chunk in enumerate(chunks):
            with self.bp.page(self.file_id,ids[i],write=True) as p:
                p.insert_record(_NEXT.pack(ids[i+1] if i+1<len(ids) else -1)+chunk)
        return ObjectRef(self.file_id,ids[0],len(data))

    def get(self,ref:ObjectRef)->bytes:
        if ref.file_id!=self.file_id: raise ValueError("ObjectRef belongs to a different object file")
        out=bytearray(); pid=ref.first_page_id; seen=set()
        while pid!=-1:
            if pid in seen: raise ValueError("Cycle in object page chain")
            seen.add(pid)
            with self.bp.page(ref.file_id,pid) as p: raw=p.get_record(0)
            nxt=_NEXT.unpack(raw[:4])[0]; out.extend(raw[4:]); pid=nxt
        if len(out)<ref.size: raise ValueError("Object chain is shorter than declared size")
        return bytes(out[:ref.size])

    def delete(self,ref:ObjectRef)->None:
        if ref.file_id!=self.file_id: raise ValueError("ObjectRef belongs to a different object file")
        pid=ref.first_page_id; seen=set()
        while pid!=-1:
            if pid in seen: raise ValueError("Cycle in object page chain")
            seen.add(pid)
            with self.bp.page(ref.file_id,pid) as p: nxt=_NEXT.unpack(p.get_record(0)[:4])[0]
            self.bp.delete_page(ref.file_id,pid); pid=nxt
