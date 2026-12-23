"""Column-oriented layout: one file per column.  Owner: P3"""
import json, os
from typing import Iterator
from .heap_file import HeapFile
from .record import Schema, Column

class ColumnStore:
    def __init__(self,name:str,schema:Schema,buffer_pool):
        self.name=name; self.schema=schema; self.bp=buffer_pool
        self.meta_path=os.path.join(buffer_pool.disk.data_dir,f"{name}.columns.json")
        self.columns={c.name:HeapFile(f"{name}__{c.name}",Schema([c]),buffer_pool) for c in schema.columns}
        self.num_rows=0; self.row_map={}; self.deleted=set()
        self._load()

    def _load(self):
        if os.path.exists(self.meta_path):
            with open(self.meta_path,encoding="utf8") as f: d=json.load(f)
            self.num_rows=d["num_rows"]
            self.row_map={int(k):{c:(v[0],v[1]) for c,v in m.items()} for k,m in d["row_map"].items()}
            self.deleted=set(d.get("deleted",[]))

    def _save(self):
        tmp=self.meta_path+".tmp"
        with open(tmp,"w",encoding="utf8") as f:
            json.dump({"num_rows":self.num_rows,"row_map":self.row_map,"deleted":sorted(self.deleted)},f)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp,self.meta_path)

    def insert(self,record:dict)->int:
        if set(record)!=set(self.schema.column_names()): raise ValueError("Record columns do not match schema")
        rid=self.num_rows; refs={}
        try:
            for name,store in self.columns.items():
                r=store.insert({name:record[name]}); refs[name]=(r.page_id,r.slot_id)
        except Exception:
            for name,ref in refs.items():
                from .heap_file import RID
                self.columns[name].delete(RID(*ref))
            raise
        self.row_map[rid]=refs; self.num_rows+=1; self._save()
        return rid

    def get_row(self,row_id:int)->dict:
        if row_id in self.deleted or row_id not in self.row_map: raise KeyError(row_id)
        from .heap_file import RID
        return {name:store.get(RID(*self.row_map[row_id][name]))[name] for name,store in self.columns.items()}

    def scan_column(self,col:str)->Iterator:
        if col not in self.columns: raise KeyError(col)
        for rid in range(self.num_rows):
            if rid not in self.deleted: yield rid,self.get_row(rid)[col]

    def scan_columns(self,cols:list[str])->Iterator[dict]:
        if any(c not in self.columns for c in cols): raise KeyError("Unknown column")
        for rid in range(self.num_rows):
            if rid not in self.deleted:
                row=self.get_row(rid); yield {"row_id":rid,**{c:row[c] for c in cols}}

    def delete(self,row_id:int)->None:
        if row_id in self.deleted or row_id not in self.row_map: raise KeyError(row_id)
        from .heap_file import RID
        for name,store in self.columns.items(): store.delete(RID(*self.row_map[row_id][name]))
        self.deleted.add(row_id); self._save()
