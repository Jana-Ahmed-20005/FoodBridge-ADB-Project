"""Integration tests for DatabaseEngine query executor + indexes + persistence (M2)."""
from data_gen.foodbridge_gen import generate_dataset
from engine.query.executor import DatabaseEngine


def test_insert_select_and_bplus_index(tmp_path):
    db_dir = str(tmp_path / "db")
    with DatabaseEngine(data_dir=db_dir, buffer_frames=32) as db:
        db.init_foodbridge_schema()
        db.execute("INSERT INTO regions VALUES (1, 'Cairo')")
        db.execute("INSERT INTO regions VALUES (2, 'Giza')")
        db.execute("INSERT INTO donations VALUES (101, 1, 4, 120.5, '2026-11-20 10:00:00', '2026-11-25 10:00:00')")
        db.execute("INSERT INTO donations VALUES (102, 2, 4, 80.0, '2026-11-20 11:00:00', '2026-11-22 11:00:00')")
        db.execute("INSERT INTO donations VALUES (103, 1, 7, 50.0, '2026-11-20 12:00:00', '2026-11-21 12:00:00')")

        res_seq = db.execute("SELECT donation_id, original_kg FROM donations WHERE donation_id = 102")
        assert "SeqScan" in res_seq.plan
        assert res_seq.rows == [{"donation_id": 102, "original_kg": 80.0}]

        db.execute("CREATE INDEX idx_don_id ON donations (donation_id) USING BPLUS")
        res_idx = db.execute("SELECT donation_id, original_kg FROM donations WHERE donation_id = 102")
        assert "IndexScan" in res_idx.plan
        assert res_idx.rows == res_seq.rows

        db.execute("CREATE INDEX idx_don_exp ON donations (expires_at) USING BPLUS")
        res_rng = db.execute(
            "SELECT donation_id FROM donations "
            "WHERE expires_at BETWEEN '2026-11-21 00:00:00' AND '2026-11-23 00:00:00'"
        )
        assert "IndexRangeScan" in res_rng.plan
        assert [r["donation_id"] for r in res_rng.rows] == [103, 102]


def test_lsm_index_and_auto_selection(tmp_path):
    db_dir = str(tmp_path / "db_lsm")
    data = generate_dataset(regions=3, warehouses=3, donors=10, charities=5, donations=50, readings=120, seed=42)

    with DatabaseEngine(data_dir=db_dir, buffer_frames=32) as db:
        db.init_foodbridge_schema()
        for r in data["temperature_readings"]:
            db.insert_record("temperature_readings", r)

        idx_res = db.execute("CREATE INDEX idx_read_id ON temperature_readings (reading_id) USING AUTO")
        assert "LSM" in idx_res.message

        q = db.execute("SELECT reading_id, temp_c FROM temperature_readings WHERE reading_id = 55")
        assert "IndexScan" in q.plan
        assert len(q.rows) == 1
        assert q.rows[0]["reading_id"] == 55


def test_executor_persistence_across_restart(tmp_path):
    db_dir = str(tmp_path / "db_persist")
    with DatabaseEngine(data_dir=db_dir, buffer_frames=16) as db:
        db.init_foodbridge_schema()
        db.execute("INSERT INTO regions VALUES (10, 'Port Said')")
        db.execute("CREATE INDEX idx_reg_id ON regions (region_id) USING BPLUS")

    with DatabaseEngine(data_dir=db_dir, buffer_frames=16) as db2:
        res = db2.execute("SELECT name FROM regions WHERE region_id = 10")
        assert "IndexScan" in res.plan
        assert res.rows == [{"name": "Port Said"}]
