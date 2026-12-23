"""P3 adapter for the P2 BufferPool WAL-safe page-update contract."""
class PageUpdateContractError(RuntimeError):
    pass

class PageUpdateAdapter:
    """Use P2's atomic BufferPool API; never emulate it with unsafe direct writes."""
    def __init__(self, transaction_manager, buffer_pool):
        self.transactions = transaction_manager
        self.buffer_pool = buffer_pool

    def apply(self, tx, file_id: int, page_id: int, mutate_page):
        method = getattr(self.buffer_pool, "apply_page_update", None)
        if not callable(method):
            raise PageUpdateContractError(
                "P2 BufferPool.apply_page_update is not available yet; do not fall back "
                "to direct page mutation because it would violate WAL-before-data ordering"
            )
        return method(tx.txid, file_id, page_id, mutate_page, self.transactions.wal)
