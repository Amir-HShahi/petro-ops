"""Asks the local LLM for a grounded answer with the `question_answering` prompt."""

import json
import time
from pathlib import Path
from typing import Any

import structlog

from offline_rag.rag.domain.context_assembly import AssembledContext
from offline_rag.rag.domain.grounded_answer import Citation, GroundedAnswer
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.infrastructure.errors import AnswerMalformedError, LlmUnavailableError
from offline_rag.rag.infrastructure.model_registry import load_registered_prompt
from offline_rag.rag.infrastructure.ollama_client import OllamaClient, ollama_options
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

log = structlog.get_logger()

_TASK = "question_answering"


class OllamaAnswerGenerator:
    """The `AnswerGenerator` port on Ollama's `/api/chat`."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_s: int,
        prompts_dir: Path,
        model_manifest_path: Path,
        max_attempts: int,
    ) -> None:
        """Create the generator.

        Args:
            base_url: The Ollama server. Only loopback addresses are accepted.
            timeout_s: How long one request may take.
            prompts_dir: The `prompts/` folder.
            model_manifest_path: The `models/manifest.yaml` file.
            max_attempts: How many answers to ask for before giving up on bad JSON.

        Raises:
            ModelUrlNotLocalError: `base_url` is not loopback.
            ModelRegistryUnavailableError: The prompt or model is not registered.
            ValueError: `max_attempts` is below 1, a wiring mistake.
        """
        if max_attempts < 1:
            msg = "max_attempts must be at least 1."
            raise ValueError(msg)
        self._client = OllamaClient(base_url=base_url, timeout_s=timeout_s)
        self._prompt = load_registered_prompt(
            task=_TASK, prompts_dir=prompts_dir, model_manifest_path=model_manifest_path
        )
        self._max_attempts = max_attempts

    def generate(
        self, *, node_id: NodeIdentifier, query: RetrievalQuery, context: AssembledContext
    ) -> GroundedAnswer:
        """Render the prompt and return the parsed answer.

        Raises:
            LlmUnavailableError: The model did not answer.
            AnswerMalformedError: No attempt gave the JSON the prompt asks for.
        """
        model = self._prompt.model
        content = self._prompt.body.format_map(
            {"node_id": str(node_id), "question": query.text, "context": context.render()}
        )
        body: dict[str, Any] = {
            "model": model.name,
            "stream": False,
            "messages": [{"role": "user", "content": content}],
            "options": ollama_options(model.params),
            "format": self._prompt.output_schema,
        }
        if "is_thinking_enabled" in model.params:
            body["think"] = model.params["is_thinking_enabled"]

        for attempt in range(1, self._max_attempts + 1):
            started = time.monotonic()
            try:
                reply = self._client.post("/api/chat", body)
                text = str(reply["message"]["content"])
            except (OSError, KeyError, TypeError, ValueError) as error:
                log.warning("answer_call_failed", model=model.name, error=type(error).__name__)
                raise LlmUnavailableError(model.name) from error
            log.info(
                "model_called",
                task=_TASK,
                prompt_version=self._prompt.version,
                model=model.name,
                model_digest=model.digest,
                attempt=attempt,
                duration_s=round(time.monotonic() - started, 1),
            )
            answer = _parse_answer(text)
            if answer is not None:
                return answer
            log.warning("answer_malformed", task=_TASK, attempt=attempt)
        raise AnswerMalformedError(attempt_count=self._max_attempts)


def _parse_answer(text: str) -> GroundedAnswer | None:
    try:
        raw = json.loads(text)
        citations = tuple(
            Citation(
                knowledge_item_id=_required_str(item, "knowledge_item_id"),
                version=_required_str(item, "version"),
                page_or_section=_required_str(item, "page_or_section"),
                quote=_required_str(item, "quote"),
            )
            for item in raw["citations"]
        )
        is_sufficient = raw["is_knowledge_sufficient"]
        if not isinstance(is_sufficient, bool):
            return None
        return GroundedAnswer(
            answer=_required_str(raw, "answer"),
            is_knowledge_sufficient=is_sufficient,
            missing_information=_required_str(raw, "missing_information"),
            citations=citations,
        )
    except (ValueError, KeyError, TypeError):
        return None


def _required_str(mapping: dict[str, Any], key: str) -> str:
    value = mapping[key]
    if not isinstance(value, str):
        raise TypeError(key)
    return value
