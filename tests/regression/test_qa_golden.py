"""Golden question-answer eval of the RAG Core on the live index (docs/evaluation-baseline.md).

It asks every question of `fixtures/golden/qa.jsonl` through the real use case, once
with the reranker off and once with it on, and measures:

- Recall@5: share of answerable questions where an expected evidence passage is among
  the chunks in the context. Evidence matches by `doc_id` (through
  `fixtures/docs/manifest.csv`) and by page or section.
- Faithfulness: share of citations whose quote is a substring of a context chunk of
  the cited KnowledgeItem version.
- Unanswerable accuracy: share of questions with no answer in the Node's knowledge
  (no evidence, or evidence outside the Node's scope) answered as insufficient.

The fixtures must be ingested and indexed first (`docs/running-ingestion.md`). It skips
when Postgres, Ollama or the index is not there. Each run writes its per-question
results to `<data_dir>/eval/`.
"""

import csv
import json
import re
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import pytest

from offline_rag.bootstrap import KnowledgeWiring, RagWiring, build_knowledge, build_rag
from offline_rag.rag.application.commands import RequestGroundedAnswer
from offline_rag.rag.domain.context_assembly import AssembledContext
from offline_rag.rag.domain.grounded_answer import GroundedAnswer
from offline_rag.rag.domain.retrieval_query import RetrievalQuery
from offline_rag.rag.infrastructure.errors import AnswerMalformedError
from offline_rag.rag.infrastructure.ollama_answer_generator import OllamaAnswerGenerator
from offline_rag.settings import Settings
from offline_rag.shared_kernel.node_identifier import NodeIdentifier

pytestmark = [pytest.mark.regression, pytest.mark.slow]

ROOT = Path(__file__).parents[2]
GOLDEN = ROOT / "fixtures" / "golden" / "qa.jsonl"
MANIFEST = ROOT / "fixtures" / "docs" / "manifest.csv"
RECALL_AT_5_TARGET = 0.80
UNANSWERABLE_TARGET = 0.90
# A substring check, not the judge score of the baseline: a quote the cited chunk
# does not contain is an invented source.
FAITHFULNESS_TARGET = 0.90


class RecordingAnswerGenerator:
    """The Ollama generator, keeping the context of the last question it answered."""

    def __init__(self, inner: OllamaAnswerGenerator) -> None:
        self._inner = inner
        self.last_context: AssembledContext | None = None

    def generate(
        self, *, node_id: NodeIdentifier, query: RetrievalQuery, context: AssembledContext
    ) -> GroundedAnswer:
        self.last_context = context
        return self._inner.generate(node_id=node_id, query=query, context=context)


@dataclass
class EvalResult:
    answerable: int = 0
    recalled: int = 0
    unanswerable: int = 0
    refused: int = 0
    citations: int = 0
    faithful_citations: int = 0
    errors: int = 0
    rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def recall_at_5(self) -> float:
        return self.recalled / self.answerable if self.answerable else 0.0

    @property
    def faithfulness(self) -> float:
        return self.faithful_citations / self.citations if self.citations else 0.0

    @property
    def unanswerable_accuracy(self) -> float:
        return self.refused / self.unanswerable if self.unanswerable else 0.0

    def summary(self) -> dict[str, float | int]:
        return {
            "questions": self.answerable + self.unanswerable,
            "answerable": self.answerable,
            "unanswerable": self.unanswerable,
            "recall_at_5": round(self.recall_at_5, 3),
            "citations": self.citations,
            "faithfulness": round(self.faithfulness, 3),
            "unanswerable_accuracy": round(self.unanswerable_accuracy, 3),
            "errors": self.errors,
        }


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _pages(page_or_section: str) -> set[int]:
    numbers = [int(number) for number in re.findall(r"\d+", page_or_section)]
    if len(numbers) == 2 and page_or_section.startswith("pp."):
        return set(range(numbers[0], numbers[1] + 1))
    return set(numbers)


def _is_evidence_chunk(
    evidence: dict[str, str],
    *,
    chunk_page_or_section: str,
    heading_path: list[str],
) -> bool:
    wanted = evidence["page_or_section"]
    if wanted.lower().startswith("page"):
        return bool(_pages(wanted) & _pages(chunk_page_or_section))
    return any(_normalized(wanted) in _normalized(heading) for heading in heading_path)


@pytest.fixture(scope="module")
def settings() -> Settings:
    loaded = Settings()
    try:
        urllib.request.urlopen(loaded.ollama_url + "/api/tags", timeout=2).close()
    except OSError as error:
        pytest.skip(f"Ollama at {loaded.ollama_url} is not reachable: {error!r}")
    try:
        with psycopg.connect(loaded.database_url, connect_timeout=3) as connection:
            row = connection.execute("SELECT count(*) FROM rag_chunk_index").fetchone()
    except psycopg.Error as error:
        pytest.skip(f"Postgres or the RAG index is not there: {error!r}")
    if row is None or row[0] == 0:
        pytest.skip("The RAG index is empty; ingest fixtures/docs and run `rag reindex`.")
    return loaded


@pytest.fixture(scope="module")
def knowledge(settings: Settings) -> Iterator[KnowledgeWiring]:
    wiring = build_knowledge(settings)
    yield wiring
    wiring.close()


@pytest.fixture(scope="module")
def versions_by_doc_id(settings: Settings) -> dict[str, tuple[str, str]]:
    """Map each manifest `doc_id` to the KnowledgeItem id and version ingested from it."""
    with psycopg.connect(settings.database_url) as connection:
        rows = connection.execute(
            "SELECT source_file_name, item_id, version_tag FROM knowledge_version"
        ).fetchall()
    by_file = {file_name: (item_id, version_tag) for file_name, item_id, version_tag in rows}
    with MANIFEST.open(encoding="utf-8") as manifest:
        return {
            row["id"]: by_file[Path(row["file"]).name]
            for row in csv.DictReader(manifest)
            if Path(row["file"]).name in by_file
        }


def _heading_paths(settings: Settings, chunk_ids: list[str]) -> dict[str, list[str]]:
    with psycopg.connect(settings.database_url) as connection:
        rows = connection.execute(
            "SELECT chunk_id, heading_path FROM rag_chunk_index WHERE chunk_id = ANY(%s)",
            (chunk_ids,),
        ).fetchall()
    return {chunk_id: list(path or []) for chunk_id, path in rows}


def _run_eval(
    settings: Settings,
    knowledge: KnowledgeWiring,
    versions_by_doc_id: dict[str, tuple[str, str]],
    *,
    is_reranked: bool,
) -> EvalResult:
    run_settings = settings.model_copy(update={"reranker_is_enabled": is_reranked})
    generator = RecordingAnswerGenerator(
        OllamaAnswerGenerator(
            base_url=run_settings.ollama_url,
            timeout_s=run_settings.model_timeout_s,
            prompts_dir=run_settings.prompts_dir,
            model_manifest_path=run_settings.model_manifest_path,
            max_attempts=run_settings.answer_max_attempts,
        )
    )
    rag: RagWiring = build_rag(
        run_settings,
        knowledge=knowledge,
        organization=knowledge.organization,
        answer_generator=generator,
    )
    result = EvalResult()
    try:
        for line in GOLDEN.read_text(encoding="utf-8").splitlines():
            if line.strip():
                _ask(json.loads(line), rag, generator, settings, versions_by_doc_id, result)
    finally:
        rag.close()
    output_dir = settings.data_dir / "eval"
    output_dir.mkdir(parents=True, exist_ok=True)
    mode = "on" if is_reranked else "off"
    (output_dir / f"qa_golden_reranker_{mode}.json").write_text(
        json.dumps({"summary": result.summary(), "questions": result.rows}, indent=1),
        encoding="utf-8",
    )
    return result


def _ask(
    question: dict[str, Any],
    rag: RagWiring,
    generator: RecordingAnswerGenerator,
    settings: Settings,
    versions_by_doc_id: dict[str, tuple[str, str]],
    result: EvalResult,
) -> None:
    is_answerable = bool(question["evidence"]) and question.get("is_in_scope", True)
    node_id = question.get("asked_from_node_id") or question["node_id"]
    generator.last_context = None
    row: dict[str, Any] = {"id": question["id"], "node_id": node_id}
    try:
        answer = rag.request_answer_handler.answer(
            RequestGroundedAnswer(node_id=NodeIdentifier(node_id), question=question["question"])
        )
    except AnswerMalformedError as error:
        answer = None
        result.errors += 1
        row["error"] = error.__class__.__name__
    passages = generator.last_context.passages if generator.last_context else ()
    chunks = [passage.chunk for passage in passages]
    headings = _heading_paths(settings, [chunk.chunk_id for chunk in chunks])
    row["context"] = [
        [
            chunk.knowledge_item_id,
            chunk.version_tag,
            chunk.page_or_section,
            headings.get(chunk.chunk_id),
        ]
        for chunk in chunks
    ]

    if is_answerable:
        result.answerable += 1
        is_recalled = any(
            versions_by_doc_id.get(evidence["doc_id"])
            == (chunk.knowledge_item_id, chunk.version_tag)
            and _is_evidence_chunk(
                evidence,
                chunk_page_or_section=chunk.page_or_section,
                heading_path=headings.get(chunk.chunk_id, []),
            )
            for evidence in question["evidence"]
            for chunk in chunks
        )
        result.recalled += is_recalled
        row["is_recalled"] = is_recalled
    else:
        result.unanswerable += 1
        is_refused = answer is not None and not answer.is_knowledge_sufficient
        result.refused += is_refused
        row["is_refused"] = is_refused

    if answer is not None:
        row["is_knowledge_sufficient"] = answer.is_knowledge_sufficient
        faithful = [
            any(
                (chunk.knowledge_item_id, chunk.version_tag)
                == (citation.knowledge_item_id, citation.version)
                and _normalized(citation.quote) in _normalized(chunk.text)
                for chunk in chunks
            )
            for citation in answer.citations
        ]
        result.citations += len(faithful)
        result.faithful_citations += sum(faithful)
        row["citations_faithful"] = faithful
    result.rows.append(row)


@pytest.fixture(scope="module")
def reranker_off(
    settings: Settings,
    knowledge: KnowledgeWiring,
    versions_by_doc_id: dict[str, tuple[str, str]],
) -> EvalResult:
    return _run_eval(settings, knowledge, versions_by_doc_id, is_reranked=False)


@pytest.fixture(scope="module")
def reranker_on(
    settings: Settings,
    knowledge: KnowledgeWiring,
    versions_by_doc_id: dict[str, tuple[str, str]],
) -> EvalResult:
    if not (settings.reranker_model_dir / "config.json").exists():
        pytest.skip(f"No reranker weights in {settings.reranker_model_dir}.")
    return _run_eval(settings, knowledge, versions_by_doc_id, is_reranked=True)


@pytest.mark.parametrize("run", ["reranker_off", "reranker_on"])
def test_recall_at_5_reaches_the_target_when_the_golden_set_is_asked(
    run: str, request: pytest.FixtureRequest
) -> None:
    result: EvalResult = request.getfixturevalue(run)

    assert result.recall_at_5 >= RECALL_AT_5_TARGET, result.summary()


@pytest.mark.parametrize("run", ["reranker_off", "reranker_on"])
def test_citations_quote_their_chunk_when_the_golden_set_is_asked(
    run: str, request: pytest.FixtureRequest
) -> None:
    result: EvalResult = request.getfixturevalue(run)

    assert result.faithfulness >= FAITHFULNESS_TARGET, result.summary()


@pytest.mark.parametrize("run", ["reranker_off", "reranker_on"])
def test_unanswerable_questions_are_refused_when_the_golden_set_is_asked(
    run: str, request: pytest.FixtureRequest
) -> None:
    result: EvalResult = request.getfixturevalue(run)

    assert result.unanswerable_accuracy >= UNANSWERABLE_TARGET, result.summary()
