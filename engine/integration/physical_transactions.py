"""P3 public facade for WAL-safe physical page updates."""

class PhysicalTransactions:
    def __init__(self, transaction_manager, buffer_pool):
        self.transactions = transaction_manager
        self.buffer_pool = buffer_pool

    def update_page(self, tx, file_id, page_id, mutate_page):
        return self.transactions.apply_buffered_page_update(
            tx, self.buffer_pool, file_id, page_id, mutate_page
        )
