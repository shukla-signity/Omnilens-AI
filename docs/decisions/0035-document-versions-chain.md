# 0035: Document versions as a chain of documents

- **Date:** 2026-12-24
- **Phase:** P3.5
- **Status:** Accepted

## Context
An extended or corrected file ("guide-v2.pdf") was an unrelated new document: chats kept searching v1 and nothing recorded that v2 replaced it. Old answers cite v1 (source snapshots, migration 0007), so v1 must stay openable.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Version chain on `documents` | `version_of` (previous version) + `version`; each version a full document; chats move to the newest | Retrieval, citations, delete, chats unchanged; old citations exact | Unchanged pages' rows are copied | Good | High |
| Shared pages across versions | Chunks belong to page fingerprints; versions point to pages | No duplicated rows | Every query changes; deleting a version gets tricky | Fine | High, much more code |
| No versions, "replace in chat" | New document + a swap button | Smallest | No lineage; near-duplicate library | Perfect | Low |

## Decision
We chose the **version chain**. A new version is uploaded with `POST /documents/{id}/versions`. Chats switch from the old version to the new one **when the new one becomes ready**, in the same transaction, so a chat never has a gap with nothing to search. The library lists only the newest version of each chain.

## Consequences
- Easier: everything that reads `documents`/`chunks` keeps working; a citation always points at the exact text it was made from.
- Harder: storage grows with copied rows (about 7,000 rows for the largest PDF so far); deleting the newest version does not bring chats back to the previous one.
- Revisit if storage becomes a problem, then share rows by fingerprint (option 2).

## What I learned
(Owner to write after step 7.)
