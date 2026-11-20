"""Unified table API over row or column layout.  Owner: P3

Everything above storage (indexes, query executor) talks only to Table.
"""
from typing import Iterator
from .storage.heap_file import HeapFile
from .storage.column_store import ColumnStore
from .storage.buffer_pool import BufferPool
from .storage.record import Schema

class Table:
    def __init__(self,name:str,schema:Schema,buffer_pool:BufferPool,layout:str="row"):
        if layout not in ("row","column"): raise ValueError("layout must be row or column")
        self.name=name; self.schema=schema; self.layout=layout; self.bp=buffer_pool
        self.store=HeapFile(name,schema,buffer_pool) if layout=="row" else ColumnStore(name,schema,buffer_pool)

    def insert(self,record:dict): return self.store.insert(record)
    def get(self,rid):
        if self.layout=="row": return self.store.get(rid)
        return self.store.get_row(rid)
    def update(self,rid,record):
        if self.layout=="row": return self.store.update(rid,record)
        raise NotImplementedError("ColumnStore updates are not supported in this milestone")
    def delete(self,rid):
        if self.layout=="row": return self.store.delete(rid)
        return self.store.delete(rid)
    def scan(self,columns:list[str]|None=None)->Iterator:
        if self.layout=="row":
            for rid,row in self.store.scan():
                yield rid,row if columns is None else {c:row[c] for c in columns}
        else:
            cols=columns or self.schema.column_names()
            yield from self.store.scan_columns(cols)