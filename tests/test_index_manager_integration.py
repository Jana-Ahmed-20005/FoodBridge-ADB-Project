"""End-to-end tests for IndexManager decisions and real index maintenance.

These tests go through DatabaseEngine so they cover Catalog, Table, IndexManager,
B+Tree/LSM creation, index updates on later inserts, query planning, and restart.
"""
from engine.query.executor import DatabaseEngine


def _insert_regions(db, count, start=1):
    for region_id in range(start, start + count):
        db.execute(f"INSERT INTO regions VALUES ({region_id}, 'Region {region_id}')")


def test_bplus_index_is_built_and_maintained_after_creation(tmp_path):
    data_dir = str(tmp_path / "bplus_db")

    with DatabaseEngine(data_dir=data_dir, buffer_frames=16) as db:
        db.init_foodbridge_schema()
        _insert_regions(db, 3)

        created = db.execute(
            "CREATE INDEX idx_regions_id ON regions (region_id) USING BPLUS"
        )
        assert "BPLUS" in created.message

        # Insert after index creation: DatabaseEngine must update the B+ Tree.
        db.execute("INSERT INTO regions VALUES (4, 'Region 4')")

        result = db.execute(
            "SELECT region_id, name FROM regions WHERE region_id = 4"
        )
        assert "IndexScan" in result.plan
        assert result.rows == [{"region_id": 4, "name": "Region 4"}]

    # The catalog and B+ Tree pages must both survive a restart.
    with DatabaseEngine(data_dir=data_dir, buffer_frames=16) as db:
        result = db.execute(
            "SELECT region_id, name FROM regions WHERE region_id = 2"
        )
        assert "IndexScan" in result.plan
        assert result.rows == [{"region_id": 2, "name": "Region 2"}]


def test_index_manager_auto_selects_lsm_and_lsm_is_maintained(tmp_path):
    data_dir = str(tmp_path / "lsm_db")

    with DatabaseEngine(data_dir=data_dir, buffer_frames=16) as db:
        db.init_foodbridge_schema()
        _insert_regions(db, 7)

        # Generate a write-heavy workload: 7 writes and 3 reads.
        for _ in range(3):
            db.execute("SELECT region_id FROM regions WHERE region_id = 1")

        created = db.execute(
            "CREATE INDEX idx_regions_lsm ON regions (region_id) USING AUTO"
        )
        assert "LSM" in created.message
        assert db.indexes["idx_regions_lsm"]["kind"] == "lsm"

        # Writes after index creation must be inserted into the LSM MemTable.
        db.execute("INSERT INTO regions VALUES (8, 'Region 8')")
        result = db.execute(
            "SELECT region_id, name FROM regions WHERE region_id = 8"
        )
        assert "IndexScan" in result.plan
        assert result.rows == [{"region_id": 8, "name": "Region 8"}]

    # DatabaseEngine.close() flushes LSM MemTables before closing.
    with DatabaseEngine(data_dir=data_dir, buffer_frames=16) as db:
        assert db.indexes["idx_regions_lsm"]["kind"] == "lsm"
        result = db.execute(
            "SELECT region_id, name FROM regions WHERE region_id = 8"
        )
        assert "IndexScan" in result.plan
        assert result.rows == [{"region_id": 8, "name": "Region 8"}]
