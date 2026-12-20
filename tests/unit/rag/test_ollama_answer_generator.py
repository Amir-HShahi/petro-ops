import json
from pathlib import Path
from typing import Any

import pytest
from structlog.testing import capture_logs

from offline_rag.rag.domain.context_assembly import AssembledContext, ContextPassage
from offline_rag.rag.domain.grounded_answer import Citation
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.domain.retrieved_chunk import RetrievedChunk, SimilarityScore
from offline_rag.rag.infrastructure.errors import (
    AnswerMalformedError,
    LlmUnavailableError,
    ModelRegistryUnavailableError,
    ModelUrlNotLocalError,
)
from offline_rag.rag.infrastructure.ollama_answer_generator import OllamaAnswerGenerator
from offline_rag.rag.infrastructure.ollama_client import OllamaClient
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

ROOT = Path(__file__).parents[3]
QUESTION = "SECRET-QUESTION about P-101"
NODE = NodeIdentifier("platform_sp12")

GOOD = {
    "answer": "SECRET-ANSWER",
    "is_knowledge_sufficient": True,
    "missing_information": "",
    "citations": [
        {"knowledge_item_id": "k1", "version": "v2", "page_or_section": "p. 4", "quote": "seal"}
    ],
}


def reply_with(content: str) -> dict[str, Any]:
    return {"message": {"content": content}}


class Script:
    def __init__(self, replies: list[dict[str, Any] | Exception]) -> None:
        self.replies = replies
        self.bodies: list[dict[str, Any]] = []

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        assert path == "/api/chat"
        self.bodies.append(body)
        reply = self.replies[len(self.bodies) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


def build(
    monkeypatch: pytest.MonkeyPatch, replies: list[dict[str, Any] | Exception], attempts: int = 2
) -> tuple[OllamaAnswerGenerator, Script]:
    script = Script(replies)
    monkeypatch.setattr(OllamaClient, "post", lambda _c, path, body: script.post(path, body))
    generator = OllamaAnswerGenerator(
        base_url="http://127.0.0.1:11434",
        timeout_s=5,
        prompts_dir=ROOT / "prompts",
        model_manifest_path=ROOT / "models" / "manifest.yaml",
        max_attempts=attempts,
    )
    return generator, script


def context() -> AssembledContext:
    chunk = RetrievedChunk(
        chunk_id="c1",
        knowledge_item_id="k1",
        version_tag="v2",
        order=0,
        page_or_section="p. 4",
        text="The seal is replaced yearly.",
        token_count=6,
        score=SimilarityScore(1.0),
    )
    return AssembledContext(passages=(ContextPassage(number=1, chunk=chunk),))


def generate(generator: OllamaAnswerGenerator) -> Any:
    return generator.generate(node_id=NODE, query=RetrievalQuery(QUESTION), context=context())


def test_generate_maps_the_json_to_a_grounded_answer_when_the_reply_is_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator, _ = build(monkeypatch, [reply_with(json.dumps(GOOD))])

    answer = generate(generator)

    assert answer.answer == "SECRET-ANSWER"
    assert answer.is_knowledge_sufficient is True
    assert answer.retrieved_chunk_count == 0
    assert answer.citations == (
        Citation(knowledge_item_id="k1", version="v2", page_or_section="p. 4", quote="seal"),
    )


def test_generate_sends_the_rendered_prompt_and_the_schema_when_called(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator, script = build(monkeypatch, [reply_with(json.dumps(GOOD))])

    generate(generator)

    body = script.bodies[0]
    prompt = body["messages"][0]["content"]
    assert "Node platform_sp12" in prompt
    assert "[1] knowledge_item_id=k1 version=v2 page_or_section=p. 4" in prompt
    assert "The seal is replaced yearly." in prompt
    assert QUESTION in prompt
    assert body["format"]["required"] == [
        "answer",
        "is_knowledge_sufficient",
        "missing_information",
        "citations",
    ]
    assert body["stream"] is False
    assert body["options"]["temperature"] == 0


def test_generate_retries_when_the_first_reply_is_not_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator, script = build(monkeypatch, [reply_with("not json"), reply_with(json.dumps(GOOD))])

    answer = generate(generator)

    assert answer.answer == "SECRET-ANSWER"
    assert len(script.bodies) == 2


@pytest.mark.parametrize(
    "bad",
    [
        "[]",
        json.dumps({**GOOD, "is_knowledge_sufficient": "yes"}),
        json.dumps({**GOOD, "citations": [{"version": "v2"}]}),
        json.dumps({k: v for k, v in GOOD.items() if k != "answer"}),
    ],
)
def test_generate_raises_malformed_after_max_attempts_when_json_has_the_wrong_shape(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    generator, script = build(monkeypatch, [reply_with(bad)] * 3, attempts=3)

    with pytest.raises(AnswerMalformedError) as raised:
        generate(generator)

    assert raised.value.details == {"attempt_count": 3}
    assert len(script.bodies) == 3


@pytest.mark.parametrize("failure", [OSError("down"), {"no": "message"}])
def test_generate_raises_llm_unavailable_without_retry_when_ollama_fails(
    monkeypatch: pytest.MonkeyPatch, failure: dict[str, Any] | Exception
) -> None:
    generator, script = build(monkeypatch, [failure, reply_with(json.dumps(GOOD))])

    with pytest.raises(LlmUnavailableError):
        generate(generator)

    assert len(script.bodies) == 1


def test_generate_logs_model_and_prompt_but_never_question_or_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator, _ = build(monkeypatch, [reply_with(json.dumps(GOOD))])

    with capture_logs() as logs:
        generate(generator)

    called = next(entry for entry in logs if entry["event"] == "model_called")
    assert called["prompt_version"] == 2
    assert called["model"] == "gemma4:12b-it-qat"
    assert called["model_digest"]
    assert "SECRET" not in str(logs)


def test_generator_rejects_a_remote_url_or_zero_attempts_when_created() -> None:
    kwargs: dict[str, Any] = {
        "timeout_s": 5,
        "prompts_dir": ROOT / "prompts",
        "model_manifest_path": ROOT / "models" / "manifest.yaml",
    }
    with pytest.raises(ModelUrlNotLocalError):
        OllamaAnswerGenerator(base_url="http://example.com", max_attempts=1, **kwargs)
    with pytest.raises(ValueError, match="max_attempts"):
        OllamaAnswerGenerator(base_url="http://127.0.0.1:1", max_attempts=0, **kwargs)


def test_generator_raises_registry_unavailable_when_the_prompt_is_not_registered(
    tmp_path: Path,
) -> None:
    with pytest.raises(ModelRegistryUnavailableError) as raised:
        OllamaAnswerGenerator(
            base_url="http://127.0.0.1:1",
            timeout_s=5,
            prompts_dir=tmp_path,
            model_manifest_path=ROOT / "models" / "manifest.yaml",
            max_attempts=1,
        )

    assert raised.value.code == "RAG_MODEL_REGISTRY_UNAVAILABLE"
