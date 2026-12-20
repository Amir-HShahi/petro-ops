# 0014. pgvector hybrid retrieval and the indexing worker

Date: 2026-12-02
Status: Proposed

## Context
Phase 8 ([spec §21, phase 8](../project-fa.md#فاز-۸-هسته-بازیابی-rag-و-پرسش-و-پاسخ)) asks for an embedding model, a vector index of `KnowledgeChunk`s and retrieval over it. [Spec §8.1](../project-fa.md#۸۱-خط-لوله-rag) step 5 adds keyword search and metadata filters next to vector search. Everything must run offline on one machine, with local models only (ADR 0001). Knowledge data already lives in a local Postgres (ADR 0004), and ingestion steps already run as RabbitMQ workers fed by a transactional outbox (ADR 0005). Chunks come from the chunking step (ADR 0009): each one belongs to one version, and only chunks of the item's active version are retrievable.

The existing Postgres runs from the local `postgres:17.11-alpine` image, so its data volume is musl-based.

## Decision
- **Vector store:** pgvector in the existing Postgres, not a separate service.
  - The image is built in `docker/postgres/Dockerfile` from the local `postgres:17.11-alpine`, with pgvector `v0.8.1` (or the latest 0.8.x tag) compiled from source. This keeps the existing data volume valid.
  - Migration 0011 runs `CREATE EXTENSION IF NOT EXISTS vector` and creates the table `rag_chunk_index`, one row per chunk, with `embedding vector(768)` and the `embedding_model` that produced it.
  - Indexes: HNSW with `vector_cosine_ops` on `embedding`, GIN on `text_search`, and B-tree on `(owner_node_id)` and `(knowledge_item_id, version_tag)`.
- **Keyword search:** Postgres full text, in the same table. `text_search` is a generated `tsvector` column with the English config.
- **Fusion:** Reciprocal Rank Fusion of the two ranked lists.
  - `RETRIEVAL_VECTOR_CANDIDATES` (default 30) and `RETRIEVAL_KEYWORD_CANDIDATES` (default 30) set how many candidates each search returns.
  - `RETRIEVAL_RRF_K` (default 60) is the RRF constant.
  - `RETRIEVAL_TOP_K` (default 8) chunks are kept at the end of ranking (after the reranker of ADR 0017, when it is on).
  - Scope and confidentiality filters (ADR 0015) and metadata filters go in the SQL `WHERE` of both searches.
- **Indexing trigger:**
  - When the chunking step succeeds, Knowledge Management writes an outbox message on a new lane, `IngestionLane.INDEXING` (outbox as in ADR 0005).
  - A RAG indexing worker consumes it and runs `IndexKnowledgeChunks(knowledge_item_id, version_tag)`. The queue gets retry and dead-letter queues like the other lanes.
  - The ingestion still turns `COMPLETED` after chunking. Indexing is not an ingestion step.
  - Index state belongs to RAG and is shown on the pipeline page.
  - When a new version is published, the old version's vectors stay in the table. The active-version rule filters them out at query time.
  - `offline-rag rag reindex [--item <id>]` backfills the index through `IndexKnowledgeChunks`.
- **Embedding text format** for `embeddinggemma:300m`:
  - documents: `title: {heading path or "none"} | text: {chunk text}`
  - queries: `task: search result | query: {question}`
- **Active-version filter (Proposed):** both searches join `rag_chunk_index` to Knowledge Management's `knowledge_item` on `item_id` and `active_version_tag`, read-only, in the same SQL as the other filters. We chose this over an `is_active` flag kept by the indexing handler because:
  - publishing a version changes `active_version_tag` in one place, and the old chunks drop out of retrieval at once, with no second message to RAG that could be lost or arrive late;
  - it needs no extra column, no backfill and no event handler in RAG.
  The cost is that RAG's SQL reads one table of another context. Only the adapters `PgVectorIndex` and `PgVectorDuplicateReporter` know this, and a chunk whose item Knowledge Management does not know is never returned. `VectorIndex.indexed_chunk_total()` counts the same way, so the Ask tab's status line shows only searchable chunks.
- **Keyword query (Proposed):** the words of the question are joined with OR (`plainto_tsquery('english', …)` with `&` replaced by `|`) and ranked with `ts_rank`. `websearch_to_tsquery` joins them with AND, so a natural question matched almost no chunk; ranking already puts the fuller matches first.
- **Vector score:** the vector search orders by cosine distance (`<=>`) and returns `1 - distance` as the score. Vectors are sent as `'[…]'::vector` text, so no client library for pgvector is needed.
- **Embedding near-duplicates (F10, Proposed):** after indexing, `PgVectorDuplicateReporter` finds, for each chunk of the version, the best cosine similarity to the active chunks of every other item of the same Node, keeping pairs from `EMBEDDING_OVERLAP_FROM_SIMILARITY`. It hands them to Knowledge Management's `CheckEmbeddingDuplicatesHandler`, which runs the existing `DuplicateDetector` with `EMBEDDING_DUPLICATE_FROM_SIMILARITY` as the overlap threshold, `EMBEDDING_OVERLAP_FROM_SIMILARITY` as the ambiguous threshold, and `OVERLAP_MIN_CHUNK_SHARE` as the share of chunks. It only raises `overlap` flags (ambiguous or not); exact, near and metadata-variant flags stay with the hash checks. Migration 0012 adds `knowledge_duplicate_flag.source` (`lexical` or `embedding`, default `lexical`) to the key, so each check replaces only its own flags and both may flag the same pair.

## Alternatives
- **The Debian-based `pgvector/pgvector` image.** It ships pgvector ready to use, but its collations differ from those of the existing musl-based volume.
- **An `is_active` flag in `rag_chunk_index`, kept by the indexing handler.** It keeps RAG's SQL inside its own table, but a publish would need a second message to RAG, and until it is handled retrieval would show the old version.
- **`websearch_to_tsquery` for keyword search.** It joins every word with AND, which suits search boxes but drops most chunks for a full question.
- TODO: the plan records no other vector stores, keyword search methods, fusion methods or indexing triggers. Add them here if they were considered.

## Consequences
- Vectors, keyword search and filters live in one table in the database we already run. No new service is needed.
- The Postgres image is now built locally, and the build needs the pgvector sources.
- Indexing runs after ingestion completes, so a `COMPLETED` item is not searchable until its indexing message is handled. The pipeline page shows the index state.
- Old versions' vectors stay in the table and take space.
- Keyword search uses the English text search config.
- The embedding text format is specific to `embeddinggemma`. Changing the model or the format means running `offline-rag rag reindex`.
- Related: ADR 0001 (local models), ADR 0004 (Postgres storage), ADR 0005 (RabbitMQ workers and outbox), ADR 0009 (chunking), ADR 0015 (retrieval scope), ADR 0016 (grounded answer API, CLI and Ask tab), ADR 0017 (local cross-encoder reranker).

## Eval results
TBD in wave 4.
