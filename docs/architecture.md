# Architecture

```mermaid
flowchart TD
    CLI[cli.py] --> EX[Query Executor]
    EX --> PA[Parser / Tokenizer]
    EX --> IM[Index Manager]
    IM --> BP_T[B+ Tree]
    IM --> LSM[LSM Tree]
    EX --> TB[Table API]
    TB --> HF[HeapFile - row]
    TB --> CS[ColumnStore - column]
    TB --> OS[ObjectStore]
    BP_T --> BUF[Buffer Pool]
    HF --> BUF
    CS --> BUF
    OS --> BUF
    BUF --> RP[Replacer: LRU / FIFO / Clock]
    BUF --> DM[Disk Manager]
    LSM --> SST[SSTable files]
    DM --> CO[Page Codec - encryption hook]
    CO --> DISK[(Data files)]
```

## Layers
| Layer | Modules | Milestone |
|---|---|---|
| Query | `engine/query/*` | M2 (simple), M3 (full) |
| Indexing | `engine/index/*` | M2 |
| Table API | `engine/table.py`, `engine/catalog.py` | M1 |
| Layouts | `heap_file.py`, `column_store.py`, `object_store.py` | M1, M2 |
| Buffer | `buffer_pool.py`, `replacer.py` | M1 |
| Disk | `disk_manager.py`, `codec.py`, `page.py`, `record.py` | M1, M2 |

## Page format
See Section 3.1 of the implementation plan. `page_lsn` is reserved in the header for ARIES (M4).
