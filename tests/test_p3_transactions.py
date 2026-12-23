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


def test_engine_wires_p2_lock_manager_into_transaction_manager(tmp_path):
    from engine.transactions import LockMode

    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        tx = engine.begin_transaction()
        assert engine.transactions.lock_manager is engine.lock_manager
        assert engine.transactions.acquire_lock(tx, "row:regions:1", LockMode.SHARED)
        assert engine.lock_manager.held_locks(tx.txid)["row:regions:1"] is LockMode.SHARED
        tx.commit()
        assert engine.lock_manager.held_locks(tx.txid) == {}


def test_transaction_lock_upgrade_and_abort_release(tmp_path):
    from engine.transactions import LockMode

    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        tx = engine.begin_transaction()
        engine.transactions.acquire_lock(tx, "row:regions:2", LockMode.SHARED)
        engine.transactions.acquire_lock(tx, "row:regions:2", LockMode.EXCLUSIVE)
        assert engine.lock_manager.held_locks(tx.txid)["row:regions:2"] is LockMode.EXCLUSIVE
        tx.abort()
        assert engine.lock_manager.held_locks(tx.txid) == {}


def test_lock_timeout_aborts_transaction_and_releases_held_locks(tmp_path):
    from engine.transactions import LockMode, LockTimeoutError, TransactionStatus

    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        holder = engine.begin_transaction()
        waiter = engine.begin_transaction()
        engine.transactions.acquire_lock(holder, "row:regions:3", LockMode.EXCLUSIVE)
        engine.transactions.acquire_lock(waiter, "row:regions:4", LockMode.SHARED)
        with pytest.raises(LockTimeoutError):
            engine.transactions.acquire_lock(
                waiter, "row:regions:3", LockMode.EXCLUSIVE, timeout=0.01
            )
        assert waiter.status is TransactionStatus.ABORTED
        assert engine.lock_manager.held_locks(waiter.txid) == {}
        holder.abort()
