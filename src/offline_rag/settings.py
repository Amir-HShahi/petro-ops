"""Runtime settings, read from environment variables and the local `.env` file.

This is the only module allowed to read environment variables. Every field here
must also be listed in `.env.example`; a unit test checks that they match.
"""

from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, PositiveInt, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
# The embedding model reads at most 2048 tokens (models/manifest.yaml, ADR 0009).
EMBEDDING_CONTEXT_TOKENS = 2048


class Settings(BaseSettings):
    """All runtime settings of the core. Field names map to upper-case variable names.

    Relative paths are resolved from the directory the core is started in.

    Attributes:
        data_dir: Folder for the submitted source files.
        database_url: The local Postgres server as a libpq URL. Only loopback hosts
            are accepted (ADR 0005).
        database_pool_size: The most database connections one process keeps open.
        database_connect_timeout_s: How long to wait for a database connection, in seconds.
        outbox_poll_interval_s: How long the relay waits between two passes over the
            outbox, in seconds (ADR 0005).
        reconcile_after_s: How long a queued ingestion may wait after its last message,
            in seconds, before the reconciler sends a new one (ADR 0005).
        rabbitmq_url: The local RabbitMQ broker as an AMQP URL. Only loopback hosts
            are accepted (ADR 0005).
        rabbitmq_management_url: The broker's management HTTP API, with its user and
            password, read for the queue counts on the pipeline page. Only loopback
            hosts are accepted (ADR 0008).
        worker_prefetch_count: How many unacked messages one worker holds at once.
        worker_max_attempts: How many times a worker step is tried before its
            ingestion fails and the message goes to the dead-letter queue.
        worker_retry_delay_s: How long a failed step waits in the retry queue, in seconds.
        api_host: The address the ingestion API listens on. Only loopback addresses
            are accepted (ADR 0006).
        api_port: The TCP port the ingestion API listens on.
        max_file_mb: The largest file that can be submitted, in megabytes.
        node_registry_path: CSV file of Nodes that `organization import-nodes`
            registers by default (spec §6.1).
        log_level: Lowest log level that is written.
        min_page_text_chars: A PDF page with fewer non-space characters than this
            has no usable text layer and is left for the LVM.
        libreoffice_path: The LibreOffice `soffice` program that converts DOC files,
            as a name on PATH or a full path.
        doc_conversion_timeout_s: How long one DOC conversion may take, in seconds.
        docling_models_dir: The folder with Docling's layout and table-structure
            models. They are loaded only from here, never downloaded (ADR 0007).
        ollama_url: The local Ollama server. Only loopback addresses are accepted.
        model_timeout_s: How long one model request may take, in seconds. The first
            request also loads the model.
        page_render_dpi: Resolution of page images for the vision models.
        lvm_max_attempts: How often the LVM is asked before a malformed answer fails.
        prompts_dir: The folder with the prompt registry and templates.
        model_manifest_path: The file that names the model of each role.
        chunk_target_tokens: The size a KnowledgeChunk grows to before a new one
            starts, in estimated tokens (ADR 0009).
        chunk_max_tokens: The size no KnowledgeChunk may pass, in estimated tokens.
            At least `chunk_target_tokens` and below the embedding model's context.
            Kept so a chunk's real embedding tokens stay under a quarter of that
            context, since numeric tables run up to 1.8 real tokens per estimated one.
        chunk_overlap_share: Share of a chunk, from 0 to 0.5, repeated at the start
            of the next chunk in the same section.
        duplicate_shingle_words: Words per shingle when chunk text is compared for
            duplicates and overlap (ADR 0010).
        overlap_chunk_similarity: Share of a chunk's shingles, from 0 to 1, found in
            another item, from which the chunk counts as repeating it.
        overlap_ambiguous_from_similarity: Lower share, from 0 to 1, from which a
            chunk counts towards an ambiguous overlap. Below `overlap_chunk_similarity`.
        overlap_min_chunk_share: Share of a version's chunks, from 0 to 1, that must
            repeat another item for an overlap flag.
        similar_issue_duplicate_from: Word similarity, from 0 to 1, from which a new
            Issue is flagged as a likely duplicate of an Issue of its Node (ADR 0012).
        similar_issue_overlap_from: Lower word similarity, from 0 to 1, from which a new
            Issue is flagged as overlapping. Below `similar_issue_duplicate_from`.
        embedding_batch_size: How many KnowledgeChunks are sent to the embedding
            model in one request when they are indexed.
        retrieval_vector_candidates: How many chunks the vector search returns
            before fusion (ADR 0014).
        retrieval_keyword_candidates: How many chunks the full-text search returns
            before fusion.
        retrieval_rrf_k: The constant `k` of Reciprocal Rank Fusion. A larger value
            flattens the gap between the first ranks.
        retrieval_top_k: How many fused chunks are kept for the RAG context.
        rag_context_max_tokens: The most chunk text the RAG context holds, in
            estimated tokens.
        reranker_is_enabled: Whether the cross-encoder reorders the fused chunks
            (ADR 0017).
        reranker_model_dir: The folder with the reranker weights. They are loaded
            only from here, never downloaded.
        reranker_candidates: How many fused chunks the reranker scores. At least
            `retrieval_top_k`.
        answer_max_attempts: How often the LLM is asked before a malformed answer
            fails.
        embedding_duplicate_from_similarity: Cosine similarity, from 0 to 1, of two
            versions' embeddings from which they count as near duplicates (ADR 0010).
        embedding_overlap_from_similarity: Lower cosine similarity, from 0 to 1, from
            which they count as overlapping. Below `embedding_duplicate_from_similarity`.
            Both sit above 0.967, the closest that inspection surveys sharing only a
            template came on the fixtures, so the lexical checks catch the rest.
    """

    # extra="forbid" makes a stale or misspelled variable in .env fail at startup.
    model_config = SettingsConfigDict(env_file=".env", extra="forbid")

    data_dir: Path = Path("data")
    database_url: str = "postgresql://petro_ops:petro_ops@127.0.0.1:55432/petro_ops"
    database_pool_size: PositiveInt = 5
    database_connect_timeout_s: PositiveInt = 5
    outbox_poll_interval_s: PositiveInt = 2
    reconcile_after_s: PositiveInt = 1800
    rabbitmq_url: str = "amqp://petro_ops:petro_ops@127.0.0.1:5672/%2F"
    rabbitmq_management_url: str = "http://petro_ops:petro_ops@127.0.0.1:15672"
    worker_prefetch_count: PositiveInt = 1
    worker_max_attempts: PositiveInt = 3
    worker_retry_delay_s: PositiveInt = 30
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    max_file_mb: PositiveInt = 50
    node_registry_path: Path = Path("fixtures/registry/nodes.csv")
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    min_page_text_chars: PositiveInt = 20
    libreoffice_path: str = "soffice"
    doc_conversion_timeout_s: PositiveInt = 120
    docling_models_dir: Path = Path("models/docling")
    ollama_url: str = "http://127.0.0.1:11434"
    model_timeout_s: PositiveInt = 300
    page_render_dpi: PositiveInt = 150
    lvm_max_attempts: PositiveInt = 2
    prompts_dir: Path = Path("prompts")
    model_manifest_path: Path = Path("models/manifest.yaml")
    chunk_target_tokens: PositiveInt = 220
    chunk_max_tokens: int = Field(default=280, ge=1, lt=EMBEDDING_CONTEXT_TOKENS)
    chunk_overlap_share: float = Field(default=0.12, ge=0, le=0.5)
    duplicate_shingle_words: PositiveInt = 12
    overlap_chunk_similarity: float = Field(default=0.40, gt=0, le=1)
    overlap_ambiguous_from_similarity: float = Field(default=0.25, gt=0, le=1)
    overlap_min_chunk_share: float = Field(default=0.20, gt=0, le=1)
    similar_issue_duplicate_from: float = Field(default=0.40, gt=0, le=1)
    similar_issue_overlap_from: float = Field(default=0.25, gt=0, le=1)
    embedding_batch_size: PositiveInt = 16
    retrieval_vector_candidates: PositiveInt = 30
    retrieval_keyword_candidates: PositiveInt = 30
    retrieval_rrf_k: PositiveInt = 60
    retrieval_top_k: PositiveInt = 8
    rag_context_max_tokens: PositiveInt = 4000
    reranker_is_enabled: bool = False
    reranker_model_dir: Path = Path("models/bge-reranker-v2-m3")
    reranker_candidates: PositiveInt = 20
    answer_max_attempts: PositiveInt = 2
    embedding_duplicate_from_similarity: float = Field(default=0.99, gt=0, le=1)
    embedding_overlap_from_similarity: float = Field(default=0.97, gt=0, le=1)

    @field_validator("database_url", "rabbitmq_url", "rabbitmq_management_url")
    @classmethod
    def _require_loopback_host(cls, url: str) -> str:
        # The core is offline: every socket must stay on this machine (ADR 0005).
        _check_loopback(urlsplit(url).hostname)
        return url

    @field_validator("api_host")
    @classmethod
    def _require_loopback_api_host(cls, host: str) -> str:
        # The API has no authentication; the loopback binding is its only guard (ADR 0006).
        _check_loopback(host)
        return host

    @model_validator(mode="after")
    def _check_chunk_and_overlap_limits(self) -> Self:
        if self.chunk_max_tokens < self.chunk_target_tokens:
            message = "chunk_max_tokens must be at least chunk_target_tokens"
            raise ValueError(message)
        if self.overlap_ambiguous_from_similarity >= self.overlap_chunk_similarity:
            message = "overlap_ambiguous_from_similarity must be below overlap_chunk_similarity"
            raise ValueError(message)
        if self.similar_issue_overlap_from >= self.similar_issue_duplicate_from:
            message = "similar_issue_overlap_from must be below similar_issue_duplicate_from"
            raise ValueError(message)
        return self

    @model_validator(mode="after")
    def _check_retrieval_limits(self) -> Self:
        if self.reranker_candidates < self.retrieval_top_k:
            message = "reranker_candidates must be at least retrieval_top_k"
            raise ValueError(message)
        if self.embedding_overlap_from_similarity >= self.embedding_duplicate_from_similarity:
            message = (
                "embedding_overlap_from_similarity must be below "
                "embedding_duplicate_from_similarity"
            )
            raise ValueError(message)
        return self


def _check_loopback(host: str | None) -> None:
    if host not in LOOPBACK_HOSTS:
        message = f"must point to a loopback host ({', '.join(sorted(LOOPBACK_HOSTS))})"
        raise ValueError(message)
