"""Use case: answer a Node's question from the knowledge it may see (spec §8.1)."""

from collections.abc import Sequence
from dataclasses import replace

import structlog

from offline_rag.rag.application.commands import RequestGroundedAnswer
from offline_rag.rag.application.ports import (
    AnswerGenerator,
    Embedder,
    NodeHierarchy,
    Reranker,
    VectorIndex,
)
from offline_rag.rag.domain.context_assembly import ContextAssembler
from offline_rag.rag.domain.grounded_answer import GroundedAnswer
from offline_rag.rag.domain.ranking import fuse_rankings
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieval_scope import RetrievalScopePolicy
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore

log = structlog.get_logger()


class RequestGroundedAnswerHandler:
    """Runs hybrid retrieval inside the Node's scope and asks the LLM for a cited answer.

    The LLM is not called when no chunk reaches the context. Citations of sources
    that were not in the context are dropped (plan decision 8).
    """

    def __init__(
        self,
        *,
        node_hierarchy: NodeHierarchy,
        embedder: Embedder,
        vector_index: VectorIndex,
        answer_generator: AnswerGenerator,
        reranker: Reranker | None = None,
        scope_policy: RetrievalScopePolicy | None = None,
        vector_candidates: int,
        keyword_candidates: int,
        rrf_k: int,
        top_k: int,
        reranker_candidates: int,
        context_max_tokens: int,
    ) -> None:
        """Create the handler.

        Args:
            node_hierarchy: Gives the Node's confidentiality and the hierarchy.
            embedder: Embeds the question.
            vector_index: Runs the vector and keyword searches.
            answer_generator: Asks the LLM for the answer.
            reranker: Reorders the best fused chunks. None skips reranking.
            scope_policy: Decides which Nodes' knowledge the Node may see.
            vector_candidates: Chunks the vector search returns, as
                `RETRIEVAL_VECTOR_CANDIDATES`.
            keyword_candidates: Chunks the keyword search returns, as
                `RETRIEVAL_KEYWORD_CANDIDATES`.
            rrf_k: The Reciprocal Rank Fusion constant, as `RETRIEVAL_RRF_K`.
            top_k: Fused chunks offered to the context, as `RETRIEVAL_TOP_K`.
            reranker_candidates: Fused chunks the reranker reads, as
                `RERANKER_CANDIDATES`.
            context_max_tokens: Token budget of the context, as `RAG_CONTEXT_MAX_TOKENS`.
        """
        self._node_hierarchy = node_hierarchy
        self._embedder = embedder
        self._vector_index = vector_index
        self._answer_generator = answer_generator
        self._reranker = reranker
        self._scope_policy = scope_policy or RetrievalScopePolicy()
        self._vector_candidates = vector_candidates
        self._keyword_candidates = keyword_candidates
        self._rrf_k = rrf_k
        self._top_k = top_k
        self._reranker_candidates = reranker_candidates
        self._assembler = ContextAssembler(max_tokens=context_max_tokens)

    def answer(self, command: RequestGroundedAnswer) -> GroundedAnswer:
        """Return the grounded answer with `retrieved_chunk_count` set.

        Raises:
            QuestionEmptyError: The question has no visible text.
            NodeNotFoundError: The Node is not registered.
        """
        query = RetrievalQuery(command.question)
        node_id = command.node_id
        scope = self._scope_policy.scope_for(
            node_id=node_id,
            confidentiality=self._node_hierarchy.confidentiality_of(node_id),
            hierarchy_edges=self._node_hierarchy.hierarchy_edges(),
        )
        by_vector = self._vector_index.search_by_vector(
            self._embedder.embed_query(query),
            scope=scope,
            filters=command.filters,
            limit=self._vector_candidates,
        )
        by_keyword = self._vector_index.search_by_keyword(
            query, scope=scope, filters=command.filters, limit=self._keyword_candidates
        )
        fused = fuse_rankings([by_vector, by_keyword], k=self._rrf_k)
        if self._reranker is not None and fused:
            fused = self._reranked(self._reranker, query, fused)
        context = self._assembler.assemble(fused[: self._top_k])
        log.info(
            "rag_context_assembled",
            node_id=node_id.value,
            vector_hits=len(by_vector),
            keyword_hits=len(by_keyword),
            fused=len(fused),
            passages=len(context.passages),
            context_tokens=context.token_count,
            is_reranked=self._reranker is not None,
        )
        if context.is_empty:
            return GroundedAnswer.insufficient()

        generated = self._answer_generator.generate(node_id=node_id, query=query, context=context)
        answer, dropped = generated.without_citations_outside(context)
        for citation in dropped:
            log.warning(
                "rag_citation_dropped",
                node_id=node_id.value,
                knowledge_item_id=citation.knowledge_item_id,
                version_tag=citation.version,
            )
        log.info(
            "grounded_answer_returned",
            node_id=node_id.value,
            is_knowledge_sufficient=answer.is_knowledge_sufficient,
            citations=len(answer.citations),
            dropped_citations=len(dropped),
        )
        return replace(answer, retrieved_chunk_count=len(context.passages))

    def _reranked(
        self, reranker: Reranker, query: RetrievalQuery, fused: Sequence[RetrievedChunk]
    ) -> list[RetrievedChunk]:
        reranked = reranker.rerank(query, fused[: self._reranker_candidates])
        ordered = [*reranked, *fused[self._reranker_candidates :]]
        # The assembler orders chunks by score, so the new order becomes the score
        # and whatever score the reranker adapter returns does not matter.
        return [
            replace(chunk, score=SimilarityScore(float(len(ordered) - position)))
            for position, chunk in enumerate(ordered)
        ]
