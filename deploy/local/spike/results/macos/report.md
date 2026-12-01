## Results: macos
Machine: macOS-26.7.2-arm64-arm-64bit, arm, 3 cores / 3 threads, 7.0 GB RAM, Python 3.12.10

### Step 1: embedded Postgres + pgvector
Postgres: PostgreSQL 16.2 on aarch64-apple-darwin23.5.0; pgvector 0.6.2; iterative scan: no (needs pgvector >= 0.8)
200,000 rows: insert 60.2 s, HNSW build 284.5 s, table 1075 MB, index 1563 MB, recall@40 vs exact 0.045

| Roles per user | p50 ms | p95 ms | mean ms | Rows returned (of 40) | HNSW index used |
|---|---|---|---|---|---|
| 1 | 25.4 | 55.9 | 30.3 | 3.9 | True |
| 3 | 18.5 | 28.4 | 20.0 | 11.9 | True |
| 10 | 40.7 | 96.4 | 47.4 | 34.6 | True |

### Step 2: Docling
Model load: 29.658 s; peak memory 2698.7 MB

| File | Pages | Seconds | s/page | Tables | Characters |
|---|---|---|---|---|---|
| handbook.pdf | 40 | 78.345 | 1.96 | 20 | 60593 |
| scanned.pdf | 5 | 52.299 | 10.46 | 3 | 6826 |
| policies.docx | 0 | 0.173 | 0.17 | 1 | 7660 |

### Step 3: Presidio
Load: 3.333 s; peak memory 1387.0 MB; planted fake data missed: none

| File | Characters | Seconds | chars/s | Findings |
|---|---|---|---|---|
| handbook.pdf.md | 60593 | 4.132 | 14664 | {'DATE_TIME': 217, 'LOCATION': 142, 'US_DRIVER_LICENSE': 25, 'PERSON': 8, 'NRP': 1, 'URL': 1} |
| policies.docx.md | 7660 | 0.282 | 27163 | {'DATE_TIME': 24, 'LOCATION': 11, 'US_DRIVER_LICENSE': 4, 'PERSON': 1} |
| scanned.pdf.md | 6826 | 0.238 | 28681 | {'DATE_TIME': 20, 'LOCATION': 10, 'PERSON': 5, 'US_DRIVER_LICENSE': 5} |

