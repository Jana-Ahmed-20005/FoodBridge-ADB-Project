import json
from engine.integration.embedding_sync import EmbeddingOutbox, DatabaseEmbeddingSync, EmbeddingSource

class Pipeline:
    def __init__(self): self.calls=[]
    def upsert(self,*args): self.calls.append(("upsert",args))
    def delete(self,*args): self.calls.append(("delete",args))

def test_outbox_persists_and_drains(tmp_path):
    path=tmp_path/"events.sqlite3"
    out=EmbeddingOutbox(str(path))
    out.enqueue("upsert", 7, "hello", {"kind":"product"})
    reopened=EmbeddingOutbox(str(path)); pipe=Pipeline()
    assert reopened.drain(pipe)=={"processed":1,"failed":0}
    assert pipe.calls[0][0]=="upsert" and pipe.calls[0][1][0]=="7"
    assert reopened.pending()==[]

def test_failed_event_stays_pending(tmp_path):
    class Bad:
        def upsert(self,*a): raise RuntimeError("offline")
        def delete(self,*a): raise RuntimeError("offline")
    out=EmbeddingOutbox(str(tmp_path/"q.db")); out.enqueue("upsert","x","text")
    assert out.drain(Bad())=={"processed":0,"failed":1}
    row=out.pending()[0]
    assert row["attempts"]==1 and "offline" in row["last_error"]

def test_source_mapping_and_delete(tmp_path):
    out=EmbeddingOutbox(str(tmp_path/"q.db"))
    sync=DatabaseEmbeddingSync(out,[EmbeddingSource("Products","id","description",("category",))])
    sync.record_inserted_or_updated("Products",{"id":1,"description":"apple","category":"fruit"})
    sync.record_deleted("Products",{"id":1})
    events=out.pending()
    assert [e["operation"] for e in events]==["upsert","delete"]
    assert json.loads(events[0]["metadata_json"])=={"category":"fruit"}
