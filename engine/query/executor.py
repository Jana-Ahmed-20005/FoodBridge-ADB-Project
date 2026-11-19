"""Executor: uses an index when one exists on the WHERE column, else full scan.
Prints the chosen access path (seed of the M3 plan visualization).  Owner: P4"""


class Executor:
    def __init__(self, catalog, tables: dict, indexes: dict, index_manager):
        self.catalog = catalog
        self.tables = tables
        self.indexes = indexes
        self.index_manager = index_manager

    def execute(self, stmt): raise NotImplementedError
    def explain(self, stmt) -> str: raise NotImplementedError
