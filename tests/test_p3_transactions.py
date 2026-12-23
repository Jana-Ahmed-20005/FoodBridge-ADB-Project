import pytest
from engine.query.executor import DatabaseEngine
from engine.api import Database
from engine.transactions import TransactionError, TransactionStatus


def test_transaction_wal_begin_commit_and_mvcc_visibility(tmp_path):
    path = tmp_path / "db"
    with DatabaseEngine(data_dir=str(path)) as engine:
        db = Database(engine)
        tx1 = db.transaction()
        tx1.put("regions", 1, {"name": "Cairo"})
        assert tx1.get("regions", 1) == {"name": "Cairo"}
        tx1.commit()
        assert tx1.status is TransactionStatus.COMMITTED
        tx2 = db.transaction()
        assert tx2.get("regions", 1) == {"name": "Cairo"}
        tx2.abort()
        assert tx2.status is TransactionStatus.ABORTED
        with pytest.raises(TransactionError):
            tx2.get("regions", 1)
    from engine.recovery.wal import WAL
    wal = WAL(str(path / "foodbridge.wal"), create=False)
    types = [r.type.name for r in wal.read_all()]
    wal.close()
    assert types == ["BEGIN", "COMMIT", "END", "BEGIN", "ABORT"]


def test_mvcc_snapshot_does_not_see_later_commit(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        manager = engine.transactions
        first = manager.begin()
        second = manager.begin()
        first.put("t", 1, "v1")
        first.commit()
        assert second.get("t", 1) is None
        second.abort()


def test_vectorized_api_bridge_row_and_column_layout(tmp_path):
    from engine.storage.record import Schema, Column, ColumnType
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        db.insert("regions", region_id=1, name="Cairo")
        db.insert("regions", region_id=2, name="Giza")
        assert db.select_vectorized("regions", filters={"region_id": (">=", 2)}, columns=["name"], batch_size=1) == [{"name": "Giza"}]
        schema = Schema([Column("id", ColumnType.INT, False), Column("label", ColumnType.VARCHAR, False)])
        engine.create_table("column_demo", schema, layout="column")
        db.insert("column_demo", id=1, label="a")
        db.insert("column_demo", id=2, label="b")
        assert db.select_vectorized("column_demo", filters={"id": ("BETWEEN", (1, 2))}, columns=["label"]) == [{"label": "a"}, {"label": "b"}]


def test_two_phase_commit_prepare_failure_aborts_prepared_participants():
    from engine.transactions.two_phase_commit import DistributedTransactionCoordinator
    class Participant:
        def __init__(self, participant_id, vote=True):
            self.participant_id = participant_id
            self.vote = vote
            self.events = []
        def prepare(self, txid):
            self.events.append(("prepare", txid))
            return self.vote
        def commit(self, txid): self.events.append(("commit", txid))
        def abort(self, txid): self.events.append(("abort", txid))
    a, b = Participant("a"), Participant("b", False)
    result = DistributedTransactionCoordinator([a, b]).execute("tx-1")
    assert not result.committed
    assert a.events == [("prepare", "tx-1"), ("abort", "tx-1")]
    assert b.events == [("prepare", "tx-1")]


def test_routed_operations_delegate_to_p1_router():
    from engine.integration.routed_operations import RoutedOperations
    class Router:
        def insert(self, table, record): return ("insert", table, record["region_id"])
        def get(self, region, table, key): return ("get", region, table, key)
        def scan_region(self, region, table, **kwargs): return ("scan", region, table, kwargs)
    routed = RoutedOperations(Router())
    assert routed.insert("donations", {"region_id": 3}) == ("insert", "donations", 3)
    assert routed.get(3, "donations", 10) == ("get", 3, "donations", 10)
    assert routed.scan_region(3, "donations", status="available") == ("scan", 3, "donations", {"status": "available"})


def _make_physical_page(engine, filename="physical_test.tbl"):
    file_id = engine.disk.open_file(filename)
    page = engine.bp.new_page(file_id)
    page_id = page.page_id
    engine.bp.unpin_page(file_id, page_id, True)
    return file_id, page_id


def test_physical_page_update_is_wal_logged_and_committed(tmp_path):
    from engine.storage.page import PAGE_SIZE
    with DatabaseEngine(data_dir=str(tmp_path / "physical_commit")) as engine:
        file_id, page_id = _make_physical_page(engine)
        tx = engine.begin_transaction()
        lsn = engine.physical_transactions.update_page(
            tx, file_id, page_id, lambda page: page.data.__setitem__(100, 77)
        )
        page = engine.bp.fetch_page(file_id, page_id)
        try:
            assert page.data[100] == 77
            assert page.page_lsn == lsn
        finally:
            engine.bp.unpin_page(file_id, page_id, False)
        tx.commit()
        updates = [r for r in engine.wal.read_all() if r.type.name == "UPDATE"]
        assert any(r.lsn == lsn and len(r.before_image) == PAGE_SIZE for r in updates)


def test_physical_page_update_abort_restores_before_image(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "physical_abort")) as engine:
        file_id, page_id = _make_physical_page(engine)
        page = engine.bp.fetch_page(file_id, page_id)
        try:
            before = bytes(page.data)
        finally:
            engine.bp.unpin_page(file_id, page_id, False)

        tx = engine.begin_transaction()
        engine.physical_transactions.update_page(
            tx, file_id, page_id, lambda p: p.data.__setitem__(101, 88)
        )
        tx.abort()
        page = engine.bp.fetch_page(file_id, page_id)
        try:
            # The page LSN/checksum legitimately change when the CLR is applied.
            assert bytes(page.data[:12]) == before[:12]
            assert bytes(page.data[24:]) == before[24:]
            assert page.page_lsn > 0  # compensation record LSN
        finally:
            engine.bp.unpin_page(file_id, page_id, False)
        assert any(r.type.name == "CLR" and r.txid == tx.txid for r in engine.wal.read_all())


def test_durable_2pc_retries_participant_after_commit_decision(tmp_path):
    from engine.transactions.two_phase_commit import DurableDistributedTransactionCoordinator

    class Participant:
        participant_id = "region-a"
        def __init__(self):
            self.fail_once = True
            self.events = []
        def prepare(self, txid):
            self.events.append(("prepare", txid)); return True
        def commit(self, txid):
            self.events.append(("commit", txid))
            if self.fail_once:
                self.fail_once = False
                raise RuntimeError("temporary participant failure")
        def abort(self, txid): self.events.append(("abort", txid))

    participant = Participant()
    journal = tmp_path / "2pc.jsonl"
    coordinator = DurableDistributedTransactionCoordinator([participant], journal)
    result = coordinator.execute("cross-1")
    assert not result.committed
    assert "COMMIT_DECISION" in journal.read_text(encoding="utf-8")
    recovered = coordinator.recover_in_doubt()
    assert recovered == {"completed": ["cross-1:region-a"], "unresolved": []}
    assert participant.events.count(("commit", "cross-1")) == 2
