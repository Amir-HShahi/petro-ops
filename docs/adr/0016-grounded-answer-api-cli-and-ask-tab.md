# 0016. Grounded answer API, CLI and Ask tab

Date: 2026-12-02
Status: Proposed

## Context
Spec [§8.4](../project-fa.md#۸۴-پرسش-و-پاسخ) asks that users put questions to a Node and get answers from the knowledge in that Node. The system must respect the Node's boundaries, retrieve only allowed knowledge, give source-based answers and say so when the knowledge is not enough. It also asks for suggesting related Issues, Executors or documents, and for storing an answer as Node knowledge when it should be kept.

Phase 8 builds the retrieval core: pgvector hybrid retrieval and the indexing worker (ADR 0014), the retrieval scope (ADR 0015) and a local cross-encoder reranker (ADR 0017). Answers need an entry point for users. ADR 0006 left RAG query routes to phase 8. The pipeline page (ADR 0008) and its tabs (ADR 0011, ADR 0013) are the demo surface.

`docs/domain-model.md` proposed a `RetrievalRun` aggregate with a `RetrievalRunRepository`. Open question 8 there reads: "Whether a `RetrievalRun` is stored at all. The spec asks for source references on every answer, but not for a record of each run. If runs are not stored, `RetrievalRunRepository (proposed)` is dropped." `docs/application-services.md` says the same: the port "exists only if `RetrievalRun` is approved and runs are stored at all (OQ 8). If not, the handler returns the answer and the port is dropped."

Prompt `question_answering` v1 asks for citations with a `doc_id`, a page or section and a quote.

## Decision
- **`RetrievalRun` is not stored (OQ 8).** `RequestGroundedAnswer` returns the answer to its caller. `RetrievalRunRepository` is not created. Revisit in phase 10.
- **API:** `POST /rag/answers`, bound to loopback like the rest of the API (ADR 0006).

  Request:
  ```json
  {"node_id": "platform_sp12", "question": "…", "filters": {"document_type": "PDF", "from_date": "2026-01-01", "to_date": null, "metadata": {"equipment": "P-101"}}}
  ```
  Response `200`:
  ```json
  {"answer": "…", "is_knowledge_sufficient": true, "missing_information": "",
   "citations": [{"knowledge_item_id": "…", "version": "v2", "page_or_section": "p. 4", "quote": "…"}],
   "retrieved_chunk_count": 6}
  ```
- **Rules:**
  - When retrieval finds no chunks, the LLM is not called. The answer has `is_knowledge_sufficient: false` and a fixed `missing_information` sentence.
  - Every citation must point to a chunk that was in the context. Citations that don't are dropped and logged.
  - Errors are RFC 9457 Problem Details, as in `docs/errors.md`.
- **New error codes:**

  | Code | Category | HTTP |
  |---|---|---|
  | `RAG_QUESTION_EMPTY` | domain | 422 |
  | `RAG_FILTER_INVALID` | domain | 422 |
  | `RAG_NODE_NOT_FOUND` | not found | 404 |
  | `RAG_EMBEDDING_UNAVAILABLE` | infrastructure | 503 |
  | `RAG_VECTOR_INDEX_UNAVAILABLE` | infrastructure | 503 |
  | `RAG_LLM_UNAVAILABLE` | infrastructure | 503 |
  | `RAG_ANSWER_MALFORMED` | infrastructure | 503 |
  | `RAG_RERANKER_UNAVAILABLE` | infrastructure | 503 |

- **CLI**, registered the same way as the `knowledge` and `issue` CLIs:
  - `offline-rag rag ask --node <id> [--document-type …] [--from-date …] [--to-date …] "<question>"`
  - `offline-rag rag reindex [--item <id>]`, a backfill that goes through `IndexKnowledgeChunks`.
- **Shared logic:** the API and the CLI call the same `RequestGroundedAnswer` handler and build their bodies with the same functions (`rag/interface/response_bodies.py`), as in ADR 0006.
- **Prompt `question_answering` v2:**
  - A citation carries `knowledge_item_id`, `version`, `page_or_section` and `quote`, instead of v1's `doc_id`.
  - Each context passage is labelled `[n] knowledge_item_id=… version=… page_or_section=…`.
  - v2 is the active version in `prompts/registry.yaml`.
  - A malformed JSON answer is retried up to `ANSWER_MAX_ATTEMPTS` times (default 2). After that the request fails with `RAG_ANSWER_MALFORMED`.
- **Page:** a new view, Ask, in the pipeline page's tab bar and URL hash, with plain HTML, CSS and vanilla JS (`assets/ask.js`) like the other views. No new libraries.
  - A Node picker, a question box and the filters (document type, date range).
  - The answer with numbered citations. Each citation opens its item and version in the Versions tab (ADR 0011).
  - The "insufficient knowledge" answer has its own style, so it can't be mistaken for an answer.
  - A small index-status line shows the indexed chunk count.
- **Out of scope in phase 8:**
  - Saving an answer as a `KnowledgeItem` (spec §8.4, deferred).
  - Suggesting related Issues and Executors in answers (phase 9).
  - Judging answers (phase 10).

## Alternatives
- **Store each run as a `RetrievalRun` with a `RetrievalRunRepository`,** as proposed in `docs/domain-model.md`. The spec asks for source references on every answer, not for a record of each run, and judging answers, which could use stored runs, comes in phase 10. So the decision waits for phase 10.
- TODO: no other alternatives for the route, the CLI, prompt v2 or the Ask tab were recorded in the plan.

## Consequences
- An answer is not kept anywhere. It can't be looked at again, compared across prompt versions or judged later without asking again. Phase 10 has to decide whether to store runs.
- The `RetrievalRun` invariants in `docs/domain-model.md` (scope, active version, source references, saying when knowledge is not enough) are enforced by `RequestGroundedAnswer` and its domain types, not by an aggregate.
- An empty retrieval costs no LLM call and gives the same "insufficient knowledge" answer every time.
- Dropping citations outside the context means an answer can come back with fewer citations than the LLM wrote. The log shows which were dropped.
- With `knowledge_item_id` and `version` in each citation, the page can open the cited version, and the eval can check a quote against the cited chunk.
- The API now runs embedding, retrieval and the LLM in the request, with no authentication; the loopback binding stays its only guard, as in ADR 0006 and ADR 0013.
- Prompt v1 stays in the registry but is no longer active.

## Eval results
TBD in wave 4.
