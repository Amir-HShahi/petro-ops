# 0015. Retrieval scope: owner and descendants, capped by confidentiality

Date: 2026-12-02
Status: Proposed

## Context
Phase 8 adds question answering over the knowledge of a Node. Spec §8.4 (question and answer, in [`docs/project-fa.md`](../project-fa.md)) says the system answers from the knowledge in the Node and:

- respects the Node's boundaries,
- retrieves only permitted knowledge,
- gives source-based answers,
- says so when the knowledge is not enough.

What "the Node's boundaries" means was open. `docs/domain-model.md` lists it as open question 5, "Node scope rule. What does a Node own, and what may cross its edge?", with three options:

- (a) a strict owner: every `KnowledgeItem`, Issue and Executor belongs to exactly one Node, and nothing is shared;
- (b) an owner plus read access for ancestor Nodes within Layer rules and confidentiality limits;
- (c) the same `KnowledgeItem` may be held by several Nodes.

Until now `RetrievalScopePolicy` (`docs/domain-model.md`, RAG Core; spec §8.1 step 3, §8.4, §6.1) had only the strict owner rule (a). `docs/application-services.md` §3 says `RequestGroundedAnswer` keeps that rule "until OQ 5 and the 'Confidentiality Per Layer' hotspot are decided". The hotspot (`docs/discovery-report.md`) asks what each Layer may see.

Nodes and `KnowledgeItem`s already carry a `ConfidentialityLevel` (`public`, `internal`, `confidential`) from `src/offline_rag/shared_kernel/confidentiality_level.py` (spec §6.1, §7.5). Publishing a new version already makes the old version's chunks "no longer retrievable" (`docs/application-services.md` §2).

The plan for phase 8 (`docs/plans/phase-8-rag-core.md` §2, decisions 1–3) settles these points. This ADR records them.

## Decision
OQ 5 is resolved as **"owner and descendants, capped by confidentiality"**. Seen from the reading side, this is option (b): an ancestor Node may read the items of the Nodes below it.

1. **Scope.** A Node sees the `KnowledgeItem`s of itself and of every Node below it in the hierarchy, at any depth. It never sees those of its parent, its siblings or any other ancestor.
2. **Confidentiality cap.** On top of scope, an item is visible only if `item.confidentiality <= node.confidentiality`, with the order `public < internal < confidential`.
3. **Active version only.** Retrieval uses only the chunks of each item's active version. Chunks and vectors of older versions stay stored but are filtered out.

Domain types, in `rag/domain/` (pure, no I/O):

- `RetrievalScopePolicy` takes the requesting Node, its confidentiality and the hierarchy edges. It returns a `RetrievalScope`.
- `RetrievalScope` holds the allowed owner Node ids (the Node and all its descendants) and the highest confidentiality level allowed.
- `MetadataFilter` holds the user's filters: document type, a date range and metadata equality. It rejects `from_date > to_date` with `RAG_FILTER_INVALID`.

Enforcement:

- The `VectorIndex` port's `search_by_vector` and `search_by_keyword` both take a `RetrievalScope` and a `MetadataFilter`.
- The pgvector adapter puts scope, confidentiality, the active-version rule and the user filters in the SQL `WHERE` clause (ADR 0014). It doesn't filter after ranking, so out-of-scope chunks never take a candidate slot.
- ADR 0014 records how the adapter knows which version is active.
- The Node hierarchy comes from Organizational Hierarchy through RAG's `NodeHierarchy` port, never by importing `organization` in `rag.domain` or `rag.application`.

## Alternatives
- **(a) Strict owner only.** This was the interim rule in `RetrievalScopePolicy`. TODO: the plan doesn't say why it lost.
- **(c) One `KnowledgeItem` held by several Nodes.** This would also settle the "Cross-Node Duplicates" hotspot. TODO: the plan doesn't say why it lost.

## Eval results
TBD in wave 4.

## Consequences
- An upper-Layer Node can answer from its descendants' knowledge without a `TransferPackage`. A lower Node never sees knowledge from above it.
- Retrieval needs the requesting Node's descendants on every question. The scope is computed at query time, so moving a Node in the hierarchy changes what its ancestors see right away, with no reindexing.
- `rag_chunk_index` stores `owner_node_id` and `confidentiality` per chunk. If an item's owner or confidentiality ever changes, its rows must be updated too.
- `ConfidentialityLevel` is a `StrEnum`. Comparing its string values gives the wrong order (`confidential < internal < public`), so `RetrievalScopePolicy` must use an explicit rank.
- `docs/domain-model.md` (the `RetrievalScopePolicy` inputs and open question 5) and `docs/application-services.md` must be updated to say that OQ 5 is resolved (plan T4.4).
- The "Confidentiality Per Layer" hotspot is settled only for retrieval. It is still open for `TransferPackage` content.
- Related: ADR 0014 (pgvector hybrid retrieval and the indexing worker), ADR 0016 (grounded answer API, CLI and Ask tab), ADR 0017 (local cross-encoder reranker).
