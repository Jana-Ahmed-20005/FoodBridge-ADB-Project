"""Catalog: table schemas, layouts, index definitions (JSON metadata).  Owner: P3"""
import json
import os


class Catalog:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "catalog.json")
        self.tables: dict = {}
        self.indexes: dict = {}

    def load(self) -> None: raise NotImplementedError
    def save(self) -> None: raise NotImplementedError
    def create_table(self, name, schema, layout="row") -> None: raise NotImplementedError
    def create_index(self, name, table, columns, kind) -> None: raise NotImplementedError
    def get_table(self, name): raise NotImplementedError
