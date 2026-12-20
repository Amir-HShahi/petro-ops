# Phase 8 plan: RAG retrieval core and question answering

Spec: `docs/project-fa.md` §8.1, §8.4 and §21 phase 8. Design notes: `docs/domain-model.md` (RAG Core, `RetrievalScopePolicy`) and `docs/application-services.md` §3.

This plan runs in **one round** with an orchestrator and many subagents. It runs **without questions to the user**. Every open point was decided before the run (section 2). For anything else, see the rules in section 3.

## 0. Before you start (user, once)

Download the reranker weights. Ollama has no rerank API, so the reranker runs through `transformers`, which is already installed through Docling:

```bash
uv run hf download BAAI/bge-reranker-v2-m3 --local-dir models/bge-reranker-v2-m3
```

This is about 2.3 GB. `models/*` is gitignored. If the folder is missing when the run starts, the reranker code is still written, its integration and eval tests are skipped, and `RERANKER_IS_ENABLED` defaults to `false`.

## 1. Scope: phase 8 features

| # | Feature | Source |
|---|---|---|
| F1 | Connect the embedding model (`embeddinggemma:300m` on Ollama) | Spec phase 8 |
| F2 | Vector index and indexing of `KnowledgeChunk`s | Spec phase 8 |
| F3 | Hybrid retrieval: vector + keyword (Postgres full text), fused | Spec §8.1 step 5, decided in chat |
| F4 | Retrieval filtered by metadata: Node scope, confidentiality, active version, user filters | Spec phase 8, §8.4 |
| F5 | Ranking and refinement, including a local reranker | Spec §8.1 step 6, decided in chat |
| F6 | Building the RAG context: dedupe, order, token budget, source labels | Spec phase 8 |
| F7 | Question answering limited to one Node, with citations and "insufficient knowledge" | Spec §8.4 |
| F8 | Interfaces: API route, CLI command, an **Ask** tab on the pipeline page | Decided in chat |
| F9 | Prompt `question_answering` v2: `knowledge_item_id` + `version` in citations | Decided in chat |
| F10 | Embedding near-duplicates as a second score source for `DuplicateDetector` | ADR 0010 follow-up |
| F11 | Real embedding token counts on the fixtures, retune `CHUNK_MAX_TOKENS` if needed | ADR 0009 follow-up |
| F12 | Golden-set eval on `fixtures/golden/qa.jsonl`: Recall@5, faithfulness, unanswerable questions | Spec phase 8 outputs, CONTRIBUTING (eval results required) |

**Out of scope (do not build):**
- Saving an answer as a `KnowledgeItem` (spec §8.4, deferred).
- Storing `RetrievalRun`s (OQ 8, waits for phase 10).
- LLM check of the ambiguous overlap band (stays deferred).
- Suggesting related Issues and Executors in answers (phase 9).
- Judging answers (phase 10).

## 2. Decisions already made (do not re-open)

1. **Scope (OQ 5):** a Node sees the `KnowledgeItem`s of itself **and every Node below it** in the hierarchy. It never sees those of its parent, siblings or ancestors.
2. **Confidentiality:** on top of scope, an item is visible only if `item.confidentiality <= node.confidentiality` (`public < internal < confidential`). The levels are in `shared_kernel/confidentiality_level.py`.
3. **Active version only:** retrieval uses only the chunks of each item's active version.
4. **RetrievalRun (OQ 8):** not stored. `RequestGroundedAnswer` returns the answer. `RetrievalRunRepository` is not created. Revisit in phase 10.
5. **Vector store:** pgvector in the existing Postgres. Keyword search is Postgres full text (`tsvector`, English config) in the same table. Fusion is Reciprocal Rank Fusion.
   - Build the image from the local `postgres:17.11-alpine` plus pgvector compiled from source (`docker/postgres/Dockerfile`, pgvector `v0.8.1` or the latest 0.8.x tag). This keeps the existing musl-based data volume valid. Don't switch to the Debian `pgvector/pgvector` image, because its collations differ from the existing volume. Pulling or cloning sources for this build is allowed.
6. **Reranker:** cross-encoder `BAAI/bge-reranker-v2-m3` through `transformers`, loaded with `local_files_only=True` from `models/bge-reranker-v2-m3`. Add it to `models/manifest.yaml` as role `reranker`, runtime `transformers`. This is a recorded exception to "runtime: Ollama" in ADR 0001. It sits behind `RERANKER_IS_ENABLED`. The default is `true` only if the eval shows Recall@5 not worse and faithfulness not worse; otherwise `false`.
7. **Models:** never run `ollama pull`. Use only what `ollama list` shows: `embeddinggemma:300m`, `gemma4:12b-it-qat`. If Ollama is not running, the model tests skip with a clear reason.
8. **API contract (F8):**

   `POST /rag/answers`, request:
   ```json
   {"node_id": "platform_sp12", "question": "…", "filters": {"document_type": "PDF", "from_date": "2026-01-01", "to_date": null, "metadata": {"equipment": "P-101"}}}
   ```
   Response `200`:
   ```json
   {"answer": "…", "is_knowledge_sufficient": true, "missing_information": "",
    "citations": [{"knowledge_item_id": "…", "version": "v2", "page_or_section": "p. 4", "quote": "…"}],
    "retrieved_chunk_count": 6}
   ```
   - When retrieval finds no chunks, don't call the LLM. Return `is_knowledge_sufficient: false` and a fixed `missing_information` sentence.
   - Every citation must point to a chunk that was in the context. Drop citations that don't, and log them.
   - Errors use RFC 9457 Problem Details, as in `docs/errors.md`.

   CLI: `offline-rag rag ask --node <id> [--document-type …] [--from-date …] [--to-date …] "<question>"`, and `offline-rag rag reindex [--item <id>]` for a backfill. Follow how the existing `knowledge` and `issue` CLIs are registered.
9. **Indexing trigger:** after the chunking step succeeds, Knowledge Management writes an outbox message on a new lane `IngestionLane.INDEXING`. A RAG indexing worker consumes it and runs `IndexKnowledgeChunks`. The ingestion still turns `COMPLETED` after chunking. Index state is RAG's own and is shown on the pipeline page. When a new version is published, the old version's vectors stay but are filtered out by the active-version rule.
10. **Embedding text format (embeddinggemma):**
    - documents: `title: {heading path or "none"} | text: {chunk text}`
    - queries: `task: search result | query: {question}`
11. **Git:** create branch `feat/rag-core` at the start. Make one Conventional Commit per finished wave through the `commit` skill, with scope `rag` or `knowledge`. Never push, never open a PR. The user pre-approved these commits and the branch name.

## 3. Orchestration rules

- **Orchestrator:** Opus, high effort.
  - It **never edits or writes files**. It may read files, run read-only shell commands, run the check commands, run `git switch -c`, and invoke the `commit` skill.
  - It breaks every wave into the tasks below and spawns subagents through the `Agent` tool.
  - It checks each subagent's report against the "Done when" lines.
  - It re-delegates fixes, giving the failing output to a new or continued subagent.
- **Subagents:** `model: "opus"`, `effort: "medium"`. Use the specialized agent types where named (`test-writer`, `adr-writer`, `ddd-reviewer`, `spec-analyst`), and `general-purpose` otherwise.
- **Every subagent prompt** includes:
  - this file's path,
  - its task ID,
  - the files it **owns** (it may only edit those),
  - the skills it must invoke,
  - an instruction to follow `.claude/CLAUDE.md` and `.claude/rules/*`.
- **File ownership:** within a wave, no two subagents own the same file. The shared files have one owner per wave, named in the task: `settings.py`, `.env.example`, `bootstrap.py`, `pyproject.toml`, `docs/errors.md`, `models/manifest.yaml`, `prompts/registry.yaml`, migrations and `tests/fakes/rag.py`. A subagent that needs a change in a file it doesn't own reports the change. It doesn't make it.
- **Checks:**
  - A subagent runs checks only on its own files: `uv run ruff check <files>`, `uv run mypy`, `uv run pytest <its tests>`.
  - No repo-wide `ruff --fix` or formatting.
  - At the end of each wave, the orchestrator runs the full gate: `uv run ruff check . && uv run mypy && uv run lint-imports && uv run pytest tests/unit`. It delegates fixes until the gate is green, then commits.
- **No questions to the user.** If a subagent hits an open point:
  1. Pick the option most consistent with the spec, the existing ADRs and this plan.
  2. Record it in the related ADR as `Proposed`.
  3. Add it to the orchestrator's final report under "Decisions made without you".
- **Naming:** use the spec's terms (`Node`, `Layer`, `KnowledgeItem`, …). The RAG types named below were already in `docs/domain-model.md` and may be used. Any other new domain concept must reuse an existing term or be listed in the final report.
- **Retry limit:** a task that fails its "Done when" three times is reported as unfinished. It is never faked or skipped silently.

## 4. Waves and tasks

### Wave 0: setup (orchestrator only)
- `git switch -c feat/rag-core`.
- Record preflight facts for the final report:
  - `ollama list`,
  - whether `models/bge-reranker-v2-m3/config.json` exists,
  - `docker info` works,
  - `docker compose -f docker/docker-compose.yml ps`.

### Wave 1: foundations (parallel)

**T1.1 Bounded context and contracts.** Skill: `new-bounded-context` (`rag`).
- Owns: `src/offline_rag/rag/**/__init__.py`, `tests/unit/rag/`, `tests/integration/rag/`, `pyproject.toml`.
- Add `offline_rag.rag` to the layers contract. Add forbidden contracts that mirror the Issue ones:
  - RAG reads Nodes only through Organizational Hierarchy's queries.
  - RAG reads knowledge only through Knowledge Management's queries and application layer.
  - `rag.domain` and `rag.application` import neither `knowledge` nor `organization`.
- Done when: `uv run lint-imports` passes.

**T1.2 Runtime, settings and error codes.** General-purpose.
- Owns: `docker/docker-compose.yml`, `docker/postgres/Dockerfile`, `src/offline_rag/migrations/versions/0011_rag_chunk_index.py`, `settings.py`, `.env.example`, `tests/unit/test_settings.py`, `docs/errors.md`, the shared-kernel error catalog, `models/manifest.yaml`.
- Postgres image with pgvector (decision 5). Build it locally, start it, and check that `CREATE EXTENSION vector` works on the **existing** volume.
- Migration 0011:
  - `CREATE EXTENSION IF NOT EXISTS vector`.
  - Table `rag_chunk_index` with these columns:
    - `chunk_id` (PK),
    - `knowledge_item_id`, `version_tag`, `owner_node_id`, `confidentiality`, `document_type`, `item_date`, `metadata` (jsonb),
    - `heading_path`, `page_or_section`, `chunk_order`, `text`, `token_count`,
    - `embedding vector(768)`,
    - a generated `text_search tsvector`,
    - `embedding_model`, `indexed_at`.
  - An HNSW index (`vector_cosine_ops`) on `embedding`, a GIN index on `text_search`, and B-tree indexes on `(owner_node_id)` and `(knowledge_item_id, version_tag)`.
  - A downgrade.
  - Check the knowledge item and version tables first, and match the real column names and the way metadata is stored.
- Settings and `.env.example`, with a comment and unit on each, grouped in this order:
  - `EMBEDDING_BATCH_SIZE`
  - `RETRIEVAL_VECTOR_CANDIDATES` (default 30)
  - `RETRIEVAL_KEYWORD_CANDIDATES` (30)
  - `RETRIEVAL_RRF_K` (60)
  - `RETRIEVAL_TOP_K` (8)
  - `RAG_CONTEXT_MAX_TOKENS` (4000)
  - `RERANKER_IS_ENABLED` (false for now)
  - `RERANKER_MODEL_DIR` (`models/bge-reranker-v2-m3`)
  - `RERANKER_CANDIDATES` (20)
  - `ANSWER_MAX_ATTEMPTS` (2)
  - `EMBEDDING_DUPLICATE_FROM_SIMILARITY` and `EMBEDDING_OVERLAP_FROM_SIMILARITY` (placeholders 0.95 and 0.85, tuned in wave 4)
- Error codes (category → HTTP), added to `docs/errors.md` and the catalog:
  - `RAG_QUESTION_EMPTY` (domain 422)
  - `RAG_FILTER_INVALID` (domain 422)
  - `RAG_NODE_NOT_FOUND` (not found 404)
  - `RAG_EMBEDDING_UNAVAILABLE`, `RAG_VECTOR_INDEX_UNAVAILABLE`, `RAG_LLM_UNAVAILABLE`, `RAG_ANSWER_MALFORMED`, `RAG_RERANKER_UNAVAILABLE` (infrastructure 503)
  - Match the existing catalog's style, and reuse a code if an identical one already exists.
- Manifest entry for `reranker` (decision 6). Fill in `digest` as the folder's commit hash, or `unknown` if the folder is missing.
- Done when:
  - `alembic upgrade head` and `alembic downgrade -1` and `upgrade` again run on the live DB,
  - `tests/unit/test_settings.py` passes,
  - the error catalog test passes.

**T1.3 Prompt v2.** Skill: `add-prompt-version`.
- Owns: `prompts/question_answering/v2.md`, `prompts/question_answering/schema.json` (or a `schema_v2.json` if the registry pins per version; follow the registry), `prompts/registry.yaml`, `tests/unit/model_prompt/`.
- Citations use `knowledge_item_id`, `version`, `page_or_section` and `quote`.
- The context labels each passage `[n] knowledge_item_id=… version=… page_or_section=…`.
- Switch `active_version` to 2. The user approved this. Note it in the final report as "eval run in wave 4".
- Done when: the snapshot test passes.

**T1.4 ADRs for the decisions.** Agent: `adr-writer`, run four times in parallel, one ADR each.
- Owns its ADR file only.
- ADRs (next free numbers from 0014, status `Proposed`):
  - (a) pgvector hybrid retrieval and the indexing worker: decisions 5, 9 and 10.
  - (b) retrieval scope: decisions 1–3. Resolves OQ 5 as "owner and descendants, capped by confidentiality".
  - (c) the grounded answer API, CLI and Ask tab: decisions 4 and 8.
  - (d) a local cross-encoder reranker: decision 6.
- Leave an "Eval results" heading with `TBD in wave 4` where numbers belong.
- Done when: four ADR files exist and follow the `adr` skill's format.

**T1.5 Token measurement (F11), read-only part.** General-purpose.
- Owns: `scripts/measure_embedding_tokens.py`.
- For each chunk of the fixtures (run the existing chunker on `fixtures/docs` through the knowledge application code, with no DB writes), call Ollama `/api/embed` with `embeddinggemma:300m`. Record `prompt_eval_count` next to the estimated `token_count`.
- Print max, p95 and mean of the real/estimated ratio, and the largest real count.
- Write the results to the session scratchpad and give them in the report.
- Done when: the script runs and the numbers are in the report. If Ollama is down, the report says so.

→ Gate, then commit: `chore(rag): add rag context, pgvector schema, settings and phase 8 ADRs`.

### Wave 2: domain and application

**T2.1 Domain.** Skill: `new-use-case` (step 2 only). Then `test-writer` for the tests.
- Owns: `src/offline_rag/rag/domain/*`, `tests/unit/rag/test_*domain*`.
- Pure, no I/O, no third-party imports:
  - `RetrievalQuery` (normalized question; rejects blank → `RAG_QUESTION_EMPTY`).
  - `MetadataFilter` (document type, date range, metadata equality; rejects `from_date > to_date` → `RAG_FILTER_INVALID`).
  - `RetrievalScope` and `RetrievalScopePolicy`, which take the requesting Node, its confidentiality and the hierarchy edges, and return the allowed owner Node ids and the highest confidentiality (decisions 1–2).
  - `RetrievedChunk` with its `SimilarityScore`.
  - `fuse_rankings` (RRF, stable ties).
  - `ContextAssembler`, which:
    - drops chunks with an identical text fingerprint,
    - groups them per item,
    - orders them by fused score, then by chunk order,
    - cuts at `RAG_CONTEXT_MAX_TOKENS`, never mid-chunk,
    - labels each passage `[n]`.
  - `GroundedAnswer` and `Citation`, plus the rule that drops citations not in the context.
- Hypothesis property tests:
  - The assembler never goes over budget.
  - Fusion is order-independent between equal inputs.
  - The scope never contains an ancestor or a sibling.
- Done when: unit tests pass and mypy is strict-clean.

**T2.2 Ports, commands and fakes.** Runs in parallel with T2.1. It uses only the type names fixed in T2.1. If they aren't merged yet, the orchestrator runs T2.2 right after T2.1.
- Owns: `rag/application/ports.py`, `rag/application/commands.py`, `rag/application/errors.py`, `tests/fakes/rag.py`.
- Ports:
  - `Embedder` (`embed_documents`, `embed_query`),
  - `VectorIndex` (`upsert`, `search_by_vector`, `search_by_keyword`, both taking a `RetrievalScope` and a `MetadataFilter`; `delete_item_version`; `indexed_chunk_count`),
  - `ChunkSource` (chunks and item metadata of an item version),
  - `NodeHierarchy` (a Node with its confidentiality, and its descendants),
  - `Reranker`,
  - `AnswerGenerator` (renders the prompt, returns a parsed answer),
  - `Clock`.
- Commands: `IndexKnowledgeChunks(knowledge_item_id, version_tag)`, `RequestGroundedAnswer(node_id, question, filters)`.
- Write an in-memory fake for every port.
- Done when: mypy is clean and the fakes satisfy their Protocols (a typing test).

**T2.3 Use cases.** Starts after T2.1 and T2.2. Two subagents in parallel, then `test-writer` for each.
- (a) `IndexKnowledgeChunksHandler`:
  - read the chunks,
  - embed them in batches,
  - upsert them,
  - make it idempotent when re-run on the same version,
  - publish `KnowledgeChunksIndexed`.
- (b) `RequestGroundedAnswerHandler`:
  - check the Node,
  - build the scope,
  - run vector and keyword search,
  - fuse the results,
  - rerank them, if a reranker is injected,
  - take the top K,
  - build the context,
  - call the generator only when the context isn't empty,
  - check the citations,
  - return the answer with `retrieved_chunk_count`.
- Owns: `rag/application/index_knowledge_chunks.py`, `rag/application/request_grounded_answer.py`, `rag/domain/events.py` (owned by (a) only), and their tests.
- Done when:
  - unit tests cover the happy path, the empty-context path, the out-of-scope Node, a malformed answer after `ANSWER_MAX_ATTEMPTS`, and an infrastructure error for each port,
  - the full gate is green.

→ Gate, then commit: `feat(rag): add retrieval scope, hybrid ranking, context assembly and grounded answer use cases`.

### Wave 3: adapters, interfaces, UI (parallel)

**T3.1 `OllamaEmbedder`.**
- Owns: `rag/infrastructure/ollama_embedder.py`, its unit test (no server) and integration test.
- Reuse the patterns and model-registry reading from `knowledge/infrastructure/ollama_client.py` and `model_registry.py`. Don't import across contexts; copy the small parts if the import-linter rules forbid importing them.
- Use the text formats from decision 10 and the loopback check.

**T3.2 `PgVectorIndex`.**
- Owns: `rag/infrastructure/postgres_vector_index.py`, `rag/infrastructure/postgres_database.py`, `tests/integration/rag/test_postgres_vector_index.py`.
- Pass vectors as `'[…]'::vector` literals, so no new dependency is needed.
- Scope, confidentiality, active version and metadata filters all go in SQL `WHERE`.
- For the active version, join through Knowledge Management's read model, or store an `is_active` flag that the indexing handler updates. Pick one and record it in ADR (a).
- Integration tests cover each filter and the downgrade-safe schema.

**T3.3 Cross-context adapters and the indexing trigger.**
- Owns:
  - `rag/infrastructure/knowledge_chunk_source.py`, `rag/infrastructure/organization_node_hierarchy.py`,
  - `knowledge/application/ports.py` (only `IngestionLane.INDEXING`), `knowledge/application/chunk_knowledge_content.py` (write the indexing outbox message),
  - `knowledge/infrastructure/rabbitmq_topology.py` (the new queue, with retry and dead-letter queues like the others),
  - `rag/interface/indexing_worker.py`,
  - their tests.
- The backfill reindex of all active versions goes through `IndexKnowledgeChunks`.
- Follow the pattern in `issue/infrastructure/knowledge_management_reader.py`.

**T3.4 Reranker adapter.**
- Owns: `rag/infrastructure/cross_encoder_reranker.py` and its tests.
- Lazy-load once and run on CPU unless CUDA or MPS is available. Use `local_files_only=True` and set `HF_HUB_OFFLINE=1` before loading.
- Unit-test it without the model. The integration test is marked `slow` and skipped if the folder is missing.

**T3.5 `OllamaAnswerGenerator`.**
- Owns: `rag/infrastructure/ollama_answer_generator.py` and its tests.
- Render prompt v2 through the prompt registry. Send `format` = the schema. Retry malformed JSON up to `ANSWER_MAX_ATTEMPTS`.
- Map the answer to `GroundedAnswer`.

**T3.6 API and CLI.**
- Owns: `rag/interface/api.py`, `rag/interface/cli.py`, `rag/interface/response_bodies.py`, `rag/interface/errors.py`, their unit tests with fakes.
- Use the exact contract in decision 8, with Problem Details mapping for every `RAG_*` code.

**T3.7 Ask tab.**
- Owns: `knowledge/interface/pipeline_page/pipeline.html` (Ask tab only), `assets/ask.js`, `assets/pipeline.css` (Ask styles only).
- Follow `issues.js`: a Node picker, a question box and filters.
- Show the answer with numbered citations. Each citation opens the item and version in the Versions tab.
- Give the "insufficient knowledge" state a distinct style. Add a small index-status line using the indexed chunk count.
- Use no new libraries.

**T3.8 Embedding near-duplicates (F10).**
- Owns:
  - a new knowledge use case `knowledge/application/check_embedding_duplicates.py` (takes chunk similarity scores as data and runs `DuplicateDetector` with the embedding thresholds),
  - its command in `knowledge/application/commands.py`,
  - `rag/infrastructure/knowledge_duplicate_reporter.py`, which RAG calls after indexing and which finds same-Node active chunks of other items with cosine ≥ `EMBEDDING_OVERLAP_FROM_SIMILARITY`,
  - the tests.
- Lexical detection stays. Embedding scores are a second source, and flags record which source found them.

→ Gate, then commit, two commits through the `commit` skill: `feat(rag): add pgvector index, Ollama embedder and answer generator, reranker` and `feat(rag): ask questions from the API, CLI and pipeline page` (stage files per commit).

### Wave 4: wiring and live checks

**T4.1 Wiring.** Sole owner of `bootstrap.py` and of any `[project.scripts]` change in `pyproject.toml`.
- Add `RagWiring` and `build_rag(settings, *, knowledge, organization)`.
- Mount the router, start the indexing worker the same way the ingestion workers start, and register the CLI.
- Write a smoke test in `tests/smoke/` covering fixture ingestion → indexing → answer, with fakes for models if needed.

**T4.2 Live run and eval** (after T4.1).
- Owns: `tests/integration/rag/`, `tests/regression/test_qa_golden.py`, `tests/e2e/test_ask.py`.
- Steps:
  1. Bring up Postgres (pgvector build) and RabbitMQ.
  2. Run `alembic upgrade head`.
  3. Import the fixture Nodes and ingest `fixtures/docs`.
  4. Run `offline-rag rag reindex`.
  5. Run all `rag` integration tests.
  6. Run the regression eval on `qa.jsonl`. It reports Recall@5 (match evidence by `doc_id` via `fixtures/docs/manifest.csv` and by page or section), faithfulness (every citation quote is a substring of the cited chunk), and the unanswerable-question accuracy, with **reranker off and on**.
  7. Run the token measurement script against the real counts.
- Use the metric definitions and targets in `docs/evaluation-baseline.md`.
- Never pull Ollama models. If a service is down, record that and skip.

**T4.3 Tune from results.** Owner of `settings.py` and `.env.example` in this wave.
- Set the `RERANKER_IS_ENABLED` default by decision 6.
- Tune `EMBEDDING_*_SIMILARITY` on the duplicate fixtures (`tests/integration/knowledge/test_duplicate_cases_on_fixtures.py` cases).
- Lower `CHUNK_MAX_TOKENS` if the real p100 is over a quarter of 2048.

**T4.4 Docs.** Agent: `adr-writer` plus one general-purpose agent.
- Fill in the "Eval results" in the wave 1 ADRs.
- Add an ADR for the embedding near-duplicate thresholds (amends ADR 0010) and one for the real token counts (amends ADR 0009).
- Update:
  - `docs/domain-model.md` and `docs/application-services.md`: OQ 5 resolved, OQ 8 deferred to phase 10, `RetrievalRun` and `RetrievalRunRepository` marked as not built,
  - `docs/running-ingestion.md`: the pgvector build, the indexing worker, reindex and ask,
  - `docs/evaluation-baseline.md`: the numbers.

→ Gate, plus `uv run pytest tests/smoke`. Then commit: `feat(rag): wire the RAG core and record phase 8 eval results`.

### Wave 5: review and fix

- `ddd-reviewer` on the whole branch diff (`git diff master...`).
- The orchestrator invokes the `code-review` skill at level `high` on the branch.
- Delegate every confirmed finding to a general-purpose subagent, one subagent per area with disjoint files. Re-run the gate.
- Commit: `fix(rag): address phase 8 review findings`, only if there were changes.

## 5. Final report (orchestrator to user)

- What was built, by feature F1–F12, with the commit hashes.
- Eval table: Recall@5, faithfulness and unanswerable accuracy, with the reranker off and on, against the baseline targets.
- Token measurement results and any change to `CHUNK_MAX_TOKENS`.
- Tests run, with pass, fail and skip counts and the reason for each skip.
- **New or changed `.env` variables.** The user must copy them from `.env.example` into their `.env`.
- "Decisions made without you" and unfinished tasks.
- Reminder: the branch `feat/rag-core` is ready. Push it and open the PR yourself, with the ADR numbers and eval results in the PR description.
