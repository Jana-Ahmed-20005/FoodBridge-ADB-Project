"""Workload-based index selection.  Owner: P3

Documented rule:
  write_ratio > 0.6                -> "lsm"
  otherwise, or range_ratio > 0.3  -> "bplus"
"""
from dataclasses import dataclass
WRITE_THRESHOLD=0.6
RANGE_THRESHOLD=0.3

@dataclass
class WorkloadStats:
    reads:int=0
    writes:int=0
    range_queries:int=0

class IndexManager:
    def __init__(self): self.stats={}
    def record(self,table:str,op:str)->None:
        if op not in ("read","write","range"): raise ValueError("op must be read, write, or range")
        s=self.stats.setdefault(table,WorkloadStats())
        if op=="read": s.reads+=1
        elif op=="write": s.writes+=1
        else:
            s.reads+=1; s.range_queries+=1
    def recommend(self,table:str)->str:
        s=self.stats.get(table,WorkloadStats())
        total=s.reads+s.writes
        if total==0: return "bplus"
        write_ratio=s.writes/total
        range_ratio=s.range_queries/s.reads if s.reads else 0.0
        if write_ratio>WRITE_THRESHOLD: return "lsm"
        if range_ratio>RANGE_THRESHOLD: return "bplus"
        return "bplus"
