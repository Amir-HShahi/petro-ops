# 0017. Local cross-encoder reranker

Date: 2026-12-02
Status: Proposed

## Context
Spec [§8.1 step 6](../project-fa.md#۸۱-خط-لوله-rag) asks the RAG pipeline to rank and refine the retrieved knowledge before the context is assembled. Retrieval is hybrid: vector and keyword search fused with Reciprocal Rank Fusion (ADR 0014), limited to the Node's scope (ADR 0015). The grounded answer gets only the top `RETRIEVAL_TOP_K` chunks (ADR 0016), so the order of the fused candidates decides what the LLM sees.

ADR 0001 deferred the reranker to phase 8 and chose Ollama as the runtime for every model. Ollama has no rerank API, so a reranker can't run there. Everything must stay offline.

## Decision
- **Model:** the cross-encoder `BAAI/bge-reranker-v2-m3`.
- **Runtime:** `transformers`. It is already installed through Docling, so this adds no new dependency. This is a recorded exception to "runtime: Ollama" in ADR 0001. ADR 0001 still holds for every other model and is not superseded.
- **Offline loading:** weights are loaded from `models/bge-reranker-v2-m3` with `local_files_only=True`, and `HF_HUB_OFFLINE=1` is set before loading. The model is lazy-loaded once and runs on the CPU unless CUDA or MPS is available.
- **Weights:** the user downloads them once with `uv run hf download BAAI/bge-reranker-v2-m3 --local-dir models/bge-reranker-v2-m3`. They are about 2.3 GB and gitignored.
- **Manifest:** `models/manifest.yaml` lists it with role `reranker` and runtime `transformers`. The digest is the folder's commit hash, or `unknown` if the folder is missing.
- **Where it runs:** `RequestGroundedAnswer` reranks the top `RERANKER_CANDIDATES` (20) fused candidates, then takes `RETRIEVAL_TOP_K`. It is a `Reranker` port, so the handler skips reranking when no reranker is injected.
- **Switch:** `RERANKER_IS_ENABLED`. The default becomes `true` only if the wave 4 eval shows Recall@5 not worse and faithfulness not worse than with the reranker off. Otherwise it stays `false`.
- **Errors:** when the reranker can't load or run, the error code is `RAG_RERANKER_UNAVAILABLE` (infrastructure, HTTP 503), as in `docs/errors.md`.

## Alternatives
- **A reranker on Ollama.** Not possible: Ollama has no rerank API.
- **No reranker, fused order only.** This stays available as `RERANKER_IS_ENABLED=false`. The wave 4 eval decides between the two.
- TODO: no other reranker models or runtimes were recorded as considered in the phase 8 plan.

## Eval results
TBD in wave 4. The regression eval on `fixtures/golden/qa.jsonl` reports Recall@5, faithfulness and unanswerable-question accuracy with the reranker off and on.

## Consequences
- **At the start of this run (2026-12-02) the `models/bge-reranker-v2-m3` folder is missing.** The reranker code is still written, but its integration and eval tests are skipped, the manifest digest is `unknown`, and `RERANKER_IS_ENABLED` stays `false`. To turn it on, download the weights and rerun the wave 4 eval.
- Two model runtimes must now be kept offline: Ollama by the loopback check, and `transformers` by `local_files_only=True` and `HF_HUB_OFFLINE=1`.
- The first question after start-up pays the model load time, because loading is lazy. This latency is not measured yet.
- The weights add about 2.3 GB to the local `models/` folder. On machines without CUDA or MPS the reranker runs on the CPU.
- Changing the reranker model means a new manifest entry and rerunning the golden-set eval with the reranker off and on.
