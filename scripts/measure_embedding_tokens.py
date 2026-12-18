"""Compare the estimated token counts of fixture chunks with what the embedding model counts.

ADR 0009 keeps `CHUNK_MAX_TOKENS` at a quarter of the embedding model's 2048-token
context because the chunker only estimates tokens (one per four characters). This
script checks that margin. It parses every file in fixtures/docs with the parser the
text worker uses, cuts it with the domain chunker and the chunk sizes from `Settings`,
and sends each chunk to Ollama's `/api/embed`. The response's `prompt_eval_count` is
the real token count. Nothing is written to the database.

Each chunk is embedded as the indexer will embed it (plan decision 10):
`title: {heading path or "none"} | text: {chunk text}`. The raw chunk text is
embedded too, for comparison.

Pages without a text layer are left out, since reading them needs the LVM. A file
that ends up with no chunks is reported as skipped.

Run from the repository root:

    uv run python scripts/measure_embedding_tokens.py <output_dir>

It writes `chunks.csv` and `summary.json` to the output folder. It never pulls a model.
"""

import argparse
import csv
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from offline_rag.knowledge.domain.chunking import chunk_content
from offline_rag.knowledge.domain.document_format import detect_document_format
from offline_rag.knowledge.domain.extracted_content import ExtractedContent
from offline_rag.knowledge.domain.knowledge_chunk import KnowledgeChunk
from offline_rag.knowledge.domain.version_tag import VersionTag
from offline_rag.knowledge.infrastructure.approximate_tokenizer import ApproximateTokenizer
from offline_rag.knowledge.infrastructure.docling_document_parser import DoclingDocumentParser
from offline_rag.knowledge.infrastructure.errors import ModelUrlNotLocalError
from offline_rag.knowledge.infrastructure.libreoffice_doc_converter import (
    LibreOfficeDocConverter,
)
from offline_rag.knowledge.infrastructure.ollama_client import is_loopback_url
from offline_rag.settings import EMBEDDING_CONTEXT_TOKENS, Settings
from offline_rag.shared_kernel.errors import ProjectError
from offline_rag.shared_kernel.metadata_record import MetadataRecord

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "docs"
EMBEDDING_MODEL = "embeddinggemma:300m"
FIXTURE_SUFFIXES = {".doc", ".docx", ".pdf"}


@dataclass(frozen=True, kw_only=True)
class ChunkMeasurement:
    """One chunk with its estimated and real token counts."""

    file: str
    chunk_id: str
    heading_path: str
    page_start: int | None
    page_end: int | None
    char_count: int
    estimated_tokens: int
    real_tokens_document_format: int
    real_tokens_raw_text: int
    ratio_document_format: float
    ratio_raw_text: float


class OllamaEmbedCounter:
    """Asks the local Ollama server how many tokens a text takes for the embedding model."""

    def __init__(self, *, base_url: str, timeout_s: int) -> None:
        """Create the counter.

        Raises:
            ModelUrlNotLocalError: `base_url` is not a loopback address.
        """
        if not is_loopback_url(base_url):
            raise ModelUrlNotLocalError(urlsplit(base_url).hostname or base_url)
        self._embed_url = base_url.rstrip("/") + "/api/embed"
        self._tags_url = base_url.rstrip("/") + "/api/tags"
        self._timeout_s = timeout_s

    def has_model(self, model: str) -> bool:
        """Return whether the server lists the model. Raises URLError when it is down."""
        with urllib.request.urlopen(self._tags_url, timeout=10) as response:
            body: dict[str, Any] = json.load(response)
        return any(entry.get("name") == model for entry in body.get("models", []))

    def count_tokens(self, text: str) -> int:
        """Return the model's `prompt_eval_count` for one text."""
        # truncate=False makes Ollama fail instead of silently cutting a long chunk.
        payload = json.dumps({"model": EMBEDDING_MODEL, "input": text, "truncate": False})
        request = urllib.request.Request(
            self._embed_url,
            data=payload.encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=self._timeout_s) as response:
            body: dict[str, Any] = json.load(response)
        return int(body["prompt_eval_count"])


def document_text(chunk: KnowledgeChunk) -> str:
    """Return the chunk in the embeddinggemma document format of plan decision 10."""
    title = " > ".join(chunk.source_reference.heading_path) or "none"
    return f"title: {title} | text: {chunk.text}"


def text_layer_only(content: ExtractedContent, *, min_page_text_chars: int) -> ExtractedContent:
    """Return the content without the PDF pages that need the LVM."""
    pages = content.pages_without_text(min_page_text_chars=min_page_text_chars)
    if not pages:
        return content
    return content.with_page_blocks({page: [] for page in pages})


def percentile(values: list[float], share: float) -> float:
    """Return the nearest-rank percentile of the values."""
    ordered = sorted(values)
    rank = max(1, math.ceil(share * len(ordered)))
    return ordered[rank - 1]


def ratio_summary(values: list[float]) -> dict[str, float]:
    """Return max, p95 and mean, rounded for printing."""
    return {
        "max": round(max(values), 3),
        "p95": round(percentile(values, 0.95), 3),
        "mean": round(statistics.fmean(values), 3),
    }


def measure_file(
    path: Path,
    *,
    parser: DoclingDocumentParser,
    counter: OllamaEmbedCounter,
    settings: Settings,
) -> tuple[list[ChunkMeasurement], str | None]:
    """Return the measured chunks of one file, or a reason it was skipped."""
    file_name = str(path.relative_to(FIXTURES_DIR))
    file_content = path.read_bytes()
    try:
        document_format = detect_document_format(file_content, file_name=file_name)
        content = parser.parse(file_content, document_format)
    except ProjectError as error:
        return [], f"extraction failed: {error.code}: {error}"

    pages_for_lvm = content.pages_without_text(min_page_text_chars=settings.min_page_text_chars)
    content = text_layer_only(content, min_page_text_chars=settings.min_page_text_chars)
    tokenizer = ApproximateTokenizer()
    chunks = chunk_content(
        content,
        item_id=path.stem,
        version_tag=VersionTag.for_sequence_number(1),
        metadata=MetadataRecord(),
        count_tokens=tokenizer.count_tokens,
        target_tokens=settings.chunk_target_tokens,
        max_tokens=settings.chunk_max_tokens,
        overlap_share=settings.chunk_overlap_share,
    )
    if not chunks:
        reason = "no chunks"
        if pages_for_lvm:
            reason += f"; pages {list(pages_for_lvm)} have no text layer and need the LVM"
        return [], reason
    if pages_for_lvm:
        print(f"  note: pages {list(pages_for_lvm)} left out, they need the LVM")

    measurements = []
    for chunk in chunks:
        real_document = counter.count_tokens(document_text(chunk))
        real_raw = counter.count_tokens(chunk.text)
        reference = chunk.source_reference
        measurements.append(
            ChunkMeasurement(
                file=file_name,
                chunk_id=chunk.chunk_id,
                heading_path=" > ".join(reference.heading_path),
                page_start=reference.page_start,
                page_end=reference.page_end,
                char_count=len(chunk.text),
                estimated_tokens=chunk.token_count,
                real_tokens_document_format=real_document,
                real_tokens_raw_text=real_raw,
                ratio_document_format=real_document / chunk.token_count,
                ratio_raw_text=real_raw / chunk.token_count,
            )
        )
    return measurements, None


def write_csv(path: Path, measurements: list[ChunkMeasurement]) -> None:
    """Write one row per chunk."""
    rows = [asdict(measurement) for measurement in measurements]
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    """Measure every fixture and return 0, or 1 when Ollama or the model is missing."""
    argument_parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    argument_parser.add_argument("output_dir", type=Path, help="Folder for the results.")
    output_dir: Path = argument_parser.parse_args().output_dir

    settings = Settings()
    counter = OllamaEmbedCounter(base_url=settings.ollama_url, timeout_s=settings.model_timeout_s)
    try:
        if not counter.has_model(EMBEDDING_MODEL):
            print(f"Ollama does not list {EMBEDDING_MODEL}. Not pulling it; stopping.")
            return 1
    except (urllib.error.URLError, OSError) as error:
        print(f"Ollama is not reachable at {settings.ollama_url}: {error}")
        return 1

    parser = DoclingDocumentParser(
        models_dir=settings.docling_models_dir,
        doc_converter=LibreOfficeDocConverter(
            soffice_path=settings.libreoffice_path,
            timeout_s=settings.doc_conversion_timeout_s,
        ),
    )
    files = sorted(
        path for path in FIXTURES_DIR.rglob("*") if path.suffix.lower() in FIXTURE_SUFFIXES
    )
    measurements: list[ChunkMeasurement] = []
    skipped: dict[str, str] = {}
    started_s = time.monotonic()
    for path in files:
        print(f"{path.relative_to(FIXTURES_DIR)}")
        file_measurements, skip_reason = measure_file(
            path, parser=parser, counter=counter, settings=settings
        )
        if skip_reason is not None:
            print(f"  skipped: {skip_reason}")
            skipped[str(path.relative_to(FIXTURES_DIR))] = skip_reason
        measurements += file_measurements

    if not measurements:
        print("No chunks were measured.")
        return 1

    largest_real_tokens = max(m.real_tokens_document_format for m in measurements)
    quarter_context_tokens = EMBEDDING_CONTEXT_TOKENS // 4
    summary = {
        "embedding_model": EMBEDDING_MODEL,
        "chunk_target_tokens": settings.chunk_target_tokens,
        "chunk_max_tokens": settings.chunk_max_tokens,
        "chunk_overlap_share": settings.chunk_overlap_share,
        "document_count": len({m.file for m in measurements}),
        "chunk_count": len(measurements),
        "skipped_files": skipped,
        "ratio_document_format": ratio_summary([m.ratio_document_format for m in measurements]),
        "ratio_raw_text": ratio_summary([m.ratio_raw_text for m in measurements]),
        "largest_estimated_tokens": max(m.estimated_tokens for m in measurements),
        "largest_real_tokens_document_format": largest_real_tokens,
        "largest_real_tokens_raw_text": max(m.real_tokens_raw_text for m in measurements),
        "embedding_context_tokens": EMBEDDING_CONTEXT_TOKENS,
        "is_largest_real_over_quarter_context": largest_real_tokens > quarter_context_tokens,
        "elapsed_s": round(time.monotonic() - started_s, 1),
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(output_dir / "chunks.csv", measurements)
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"Wrote {output_dir / 'chunks.csv'} and {output_dir / 'summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
