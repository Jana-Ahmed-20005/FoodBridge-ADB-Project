"""FastAPI bridge for the existing FoodBridge DBMS. Does not use another database."""
from pathlib import Path
import os, sys
from typing import Any
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.query.executor import DatabaseEngine
from engine.api.database import Database
from contextlib import asynccontextmanager

DATA_DIR = os.getenv("FOODBRIDGE_DATA_DIR", str(ROOT / "data"))
engine = DatabaseEngine(data_dir=DATA_DIR)
engine.init_foodbridge_schema()
db = Database(engine)
@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    db.close()


app = FastAPI(
    title="FoodBridge API",
    version="1.0.0",
    lifespan=lifespan
)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

TABLES = set(engine.tables)
@app.get("/api/health")
def health(): return {"status":"ok", "tables":len(engine.tables)}
@app.get("/api/tables")
def list_tables(): return sorted(TABLES)
@app.get("/api/tables/{table}")
def get_table(table: str, limit: int = 500):
    if table not in TABLES: raise HTTPException(404, "Unknown table")
    try: return db.table(table).limit(max(0,min(limit,2000))).all()
    except Exception as e: raise HTTPException(400, str(e))
@app.post("/api/tables/{table}")
def insert_table(table: str, payload: dict[str, Any]):
    if table not in TABLES: raise HTTPException(404, "Unknown table")
    try:
        db.insert(table, **payload)
        return {"ok":True,"message":"Record inserted"}
    except Exception as e: raise HTTPException(400, str(e))
@app.get("/api/dashboard")
def dashboard():
    def count(t):
        try: return len(db.table(t).all())
        except Exception: return 0
    def sumcol(t,c):
        try: return round(sum(float(r.get(c) or 0) for r in db.table(t).all()),2)
        except Exception: return 0
    recent=[]
    try: recent=db.table("donations").limit(5).all()
    except Exception: pass
    alerts=0
    try:
        for r in db.table("temperature_readings").all():
            status=str(r.get("status") or "").lower()
            if status in {"unsafe","alert","critical","out_of_range"}: alerts+=1
    except Exception: pass
    return {"food_rescued_kg":sumcol("donations","original_kg"),"donations":count("donations"),"available_kg":sumcol("inventory","available_kg"),"charities":count("charities"),"inventory_records":count("inventory"),"allocations":count("allocations"),"shipments":count("shipments"),"transfers":count("transfers"),"temperature_alerts":alerts,"recent_donations":recent}

@app.on_event("shutdown")
def shutdown_database():
    db.close()
