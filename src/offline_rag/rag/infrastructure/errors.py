"""Errors raised by the RAG Core adapters.

Messages never name file paths or library errors; those go to the logs.
"""

from offline_rag.shared_kernel.errors import InfrastructureError


class EmbeddingUnavailableError(InfrastructureError):
    """The local embedding model did not answer (ADR 0001)."""

    code = "RAG_EMBEDDING_UNAVAILABLE"

    def __init__(self, model: str) -> None:
        """Create the error for the embedding model that could not answer."""
        super().__init__(
            f"The local embedding model '{model}' did not answer. Check that Ollama is "
            "running and the model is pulled, then try again.",
            details={"model": model},
        )


class VectorIndexUnavailableError(InfrastructureError):
    """The chunk index in Postgres could not be read or written (ADR 0014)."""

    code = "RAG_VECTOR_INDEX_UNAVAILABLE"

    def __init__(self, operation: str) -> None:
        """Create the error.

        Args:
            operation: What was being done, such as `search` or `index`.
        """
        super().__init__(
            "The knowledge index is not available. Check that Postgres is running with "
            "pgvector and the migrations have run, then try again.",
            details={"operation": operation},
        )


class LlmUnavailableError(InfrastructureError):
    """The local LLM did not answer a question (ADR 0001)."""

    code = "RAG_LLM_UNAVAILABLE"

    def __init__(self, model: str) -> None:
        """Create the error for the model that could not answer."""
        super().__init__(
            f"The local model '{model}' did not answer. Check that Ollama is running and "
            "the model is pulled, then try again.",
            details={"model": model},
        )


class AnswerMalformedError(InfrastructureError):
    """The LLM's answers were not the JSON the prompt asks for, on every attempt."""

    code = "RAG_ANSWER_MALFORMED"

    def __init__(self, *, attempt_count: int) -> None:
        """Create the error.

        Args:
            attempt_count: How many answers were asked for and rejected.
        """
        super().__init__(
            f"The local model gave no usable answer in {attempt_count} attempts. "
            "Try again, or ask the question in another way.",
            details={"attempt_count": attempt_count},
        )


class RerankerUnavailableError(InfrastructureError):
    """The cross-encoder reranker could not be loaded or run (ADR 0017)."""

    code = "RAG_RERANKER_UNAVAILABLE"

    def __init__(self, model: str) -> None:
        """Create the error for the reranker that could not run."""
        super().__init__(
            f"The reranker '{model}' could not run. Download its weights into "
            "RERANKER_MODEL_DIR, or set RERANKER_IS_ENABLED to false.",
            details={"model": model},
        )


class KnowledgeUnavailableError(InfrastructureError):
    """The chunks and items of Knowledge Management cannot be read."""

    code = "RAG_KNOWLEDGE_UNAVAILABLE"

    def __init__(self) -> None:
        """Create the error."""
        super().__init__(
            "The knowledge could not be read for indexing. Check that Postgres is running "
            "and DATABASE_URL points to it.",
        )


class NodeRegistryUnavailableError(InfrastructureError):
    """The registered Nodes of Organizational Hierarchy cannot be read."""

    code = "RAG_NODE_REGISTRY_UNAVAILABLE"

    def __init__(self) -> None:
        """Create the error."""
        super().__init__(
            "The registered Nodes could not be read. Check that Postgres is running "
            "and DATABASE_URL points to it.",
        )


class ModelUrlNotLocalError(InfrastructureError):
    """The model server address is not on this machine, which the offline rule forbids."""

    code = "RAG_MODEL_URL_NOT_LOCAL"

    def __init__(self, host: str) -> None:
        """Create the error for the rejected host."""
        super().__init__(
            f"The model server '{host}' is not on this machine. Set OLLAMA_URL to a "
            "loopback address such as http://127.0.0.1:11434.",
            details={"host": host},
        )


class ModelRegistryUnavailableError(InfrastructureError):
    """The prompt registry or the model manifest is missing or incomplete."""

    code = "RAG_MODEL_REGISTRY_UNAVAILABLE"

    def __init__(self, task: str) -> None:
        """Create the error.

        Args:
            task: The task whose prompt or model could not be loaded, or the model
                role when only the manifest was read.
        """
        super().__init__(
            f"The prompt or model for '{task}' could not be loaded. "
            "Check prompts/registry.yaml and models/manifest.yaml.",
            details={"task": task},
        )
