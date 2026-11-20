"""Catalog: table schemas, layouts, index definitions (JSON metadata).  Owner: P3"""
import json, os, re, tempfile
from .storage.record import Schema, Column, ColumnType

class Catalog:
    def __init__(self, data_dir: str):
        self.data_dir=data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.path=os.path.join(data_dir,"catalog.json")
        self.tables={}
        self.indexes={}
        self.load()

    def load(self):
        if not os.path.exists(self.path): return
        with open(self.path,encoding="utf8") as f: data=json.load(f)
        self.tables=data.get("tables",{})
        self.indexes=data.get("indexes",{})

    def save(self):
        data={"tables":self.tables,"indexes":self.indexes}
        fd,tmp=tempfile.mkstemp(prefix=".catalog-",dir=self.data_dir,text=True)
        try:
            with os.fdopen(fd,"w",encoding="utf8") as f:
                json.dump(data,f,indent=2); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,self.path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)

    @staticmethod
    def _identifier(value):
        if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",value):
            raise ValueError(f"Invalid identifier: {value!r}")
        return value

    @staticmethod
    def _schema_data(schema):
        if isinstance(schema,Schema):
            return [{"name":c.name,"type":c.type.value,"nullable":c.nullable} for c in schema.columns]
        if isinstance(schema,dict):
            schema=[{"name":k,"type":v} for k,v in schema.items()]
        result=[]
        for c in schema:
            typ=c["type"] if isinstance(c["type"],str) else c["type"].value
            result.append({"name":c["name"],"type":typ.upper(),"nullable":c.get("nullable",True)})
        Schema([Column(c["name"],ColumnType(c["type"]),c["nullable"]) for c in result])
        return result

    def create_table(self,name,schema,layout="row"):
        self._identifier(name)
        if layout not in ("row","column"): raise ValueError("layout must be row or column")
        if name in self.tables: raise ValueError(f"Table already exists: {name}")
        self.tables[name]={"schema":self._schema_data(schema),"layout":layout}
        self.save()

    def create_index(self,name,table,columns,kind):
        self._identifier(name); self._identifier(table)
        if table not in self.tables: raise KeyError(table)
        if isinstance(columns,str): columns=[columns]
        known={c["name"] for c in self.tables[table]["schema"]}
        if not columns or any(c not in known for c in columns): raise ValueError("Unknown or empty index columns")
        if kind not in ("bplus","lsm","auto"): raise ValueError("kind must be bplus, lsm, or auto")
        if name in self.indexes: raise ValueError(f"Index already exists: {name}")
        self.indexes[name]={"table":table,"columns":list(columns),"kind":kind}
        self.save()

    def get_table(self,name):
        if name not in self.tables: raise KeyError(name)
        item=self.tables[name]
        schema=Schema([Column(c["name"],ColumnType(c["type"]),c["nullable"]) for c in item["schema"]])
        return {"name":name,"schema":schema,"layout":item["layout"]}
