"""Row-oriented layout.  Owner: P3"""
import json, os
from typing import Iterator, NamedTuple
from .buffer_pool import BufferPool
from .page import PageType, PageFullError
from .record import Schema, serialize, deserialize

class RID(NamedTuple):
    page_id:int
    slot_id:int

class HeapFile:
    def __init__(self,name:str,schema:Schema,buffer_pool:BufferPool):
        self.name=name; self.schema=schema; self.bp=buffer_pool
        self.file_id=self.bp.disk.open_file(f"{name}.heap")
        self.free_space_map={}
        self._refresh_space_map()

    def _refresh_space_map(self):
        self.free_space_map={}
        for pid in self.bp.disk.data_page_ids(self.file_id):
            with self.bp.page(self.file_id,pid) as p:
                self.free_space_map[pid]=p.free_space()

    def insert(self,record:dict)->RID:
        raw=serialize(self.schema,record)
        for pid,free in list(self.free_space_map.items()):
            if free >= len(raw)+4:
                try:
                    with self.bp.page(self.file_id,pid,write=True) as p:
                        slot=p.insert_record(raw)
                    self.free_space_map[pid]=p.free_space()
                    return RID(pid,slot)
                except PageFullError: pass
        p=self.bp.new_page(self.file_id,PageType.HEAP); pid=p.page_id
        try: slot=p.insert_record(raw)
        finally: self.bp.unpin_page(self.file_id,pid,True)
        self.free_space_map[pid]=p.free_space()
        return RID(pid,slot)

    def get(self,rid:RID)->dict:
        with self.bp.page(self.file_id,rid.page_id) as p:
            return deserialize(self.schema,p.get_record(rid.slot_id))

    def update(self,rid:RID,record:dict)->RID:
        raw=serialize(self.schema,record)
        with self.bp.page(self.file_id,rid.page_id,write=True) as p:
            if not p.update_record(rid.slot_id,raw):
                raise ValueError("Updated record does not fit in its original page; RID stability is preserved")
            self.free_space_map[rid.page_id]=p.free_space()
        return rid

    def delete(self,rid:RID)->None:
        with self.bp.page(self.file_id,rid.page_id,write=True) as p:
            p.delete_record(rid.slot_id); self.free_space_map[rid.page_id]=p.free_space()

    def scan(self)->Iterator[tuple[RID,dict]]:
        for pid in self.bp.disk.data_page_ids(self.file_id):
            with self.bp.page(self.file_id,pid) as p:
                rows=list(p.records())
            for slot,raw in rows:
                yield RID(pid,slot),deserialize(self.schema,raw)
