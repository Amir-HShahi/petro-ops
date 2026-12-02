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
- **Active-version filter:** TODO(wave 3): T3.2 picks between a join through Knowledge Management's read model and an `is_active` flag kept up to date by the indexing handler, and records the choice and the reason here.

## Alternatives
- **The Debian-based `pgvector/pgvector` image.** It ships pgvector ready to use, but its collations differ from those of the existing musl-based volume.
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
