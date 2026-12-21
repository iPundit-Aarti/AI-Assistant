# Reference test set: sources and licenses

Used by `eval/run.py` (task 5.7, DESIGN §20).

| Files | What | Source | License |
|---|---|---|---|
| `documents/*.jsonl` (300 documents) | Company policies, procedures, datasheets and FAQs of "Halverstone Engineering", a fictional company (engineering, facilities, finance, HR, IT, sales) | Written for the Lumen project in task 0.4 and copied from `eval/datasets/spike/parts/`. No outside text was used. | Same as this repository |
| `questions.jsonl` (100 questions) | 60 spike questions (`q-…`) and 40 written for task 5.7 (`r-…`), each with its expected source documents (`expected_docs`) | Written for the Lumen project | Same as this repository |

All names, people, places and figures in the documents are made up. The documents are not public
third-party texts (DESIGN §20 says "public documents"). Using our own fictional set was the
developer's decision on 2026-12-18: it needs no downloads and has no license questions.

To add a document: add a line `{"id", "title", "text"}` to a file in `documents/`, then record
its source and license in the table above. To add a question: add a line
`{"id", "question", "expected_docs": [...]}` to `questions.jsonl`.
