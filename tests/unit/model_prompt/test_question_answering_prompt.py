import json
from pathlib import Path
from typing import Any

import yaml

PROMPT_DIR = Path(__file__).parents[3] / "prompts" / "question_answering"

CONTEXT = (
    "[1] knowledge_item_id=ki-pump-manual version=v2 page_or_section=p. 4\n"
    "Pump P-101 must be inspected every 500 running hours."
)

EXPECTED_V2 = """\
You answer questions for Node platform_sp12 using only the knowledge given below.

Each passage in the knowledge section starts with a label line:
[n] knowledge_item_id=<id> version=<version> page_or_section=<page or section>

Rules:
- Use only the passages in the knowledge section. Do not use outside knowledge.
- Every claim in the answer must cite the passage it comes from. Copy knowledge_item_id, \
version and page_or_section exactly from that passage's label, and add a short exact quote \
from the passage text.
- Cite only passages that are in the knowledge section. Never make up a knowledge_item_id, \
version or page_or_section.
- If the passages do not answer the question, set is_knowledge_sufficient to false and say in \
missing_information what is missing. Do not guess.
- If the passages answer the question, set is_knowledge_sufficient to true and set \
missing_information to an empty string.
- If a passage is out of date or replaced by a newer version, prefer the newer version and say so.
- Reply with one JSON object that matches the output schema. No text outside the JSON.

Knowledge:
[1] knowledge_item_id=ki-pump-manual version=v2 page_or_section=p. 4
Pump P-101 must be inspected every 500 running hours.

Question:
How often must pump P-101 be inspected?
"""


def _split_prompt(path: Path) -> tuple[dict[str, Any], str]:
    _, front_matter, body = path.read_text().split("---\n", 2)
    return yaml.safe_load(front_matter), body


def test_v2_renders_the_pinned_text_when_given_sample_values():
    _, body = _split_prompt(PROMPT_DIR / "v2.md")

    rendered = body.format(
        node_id="platform_sp12",
        question="How often must pump P-101 be inspected?",
        context=CONTEXT,
    )

    assert rendered == EXPECTED_V2


def test_v2_declares_only_node_question_and_context_when_loaded():
    front_matter, _ = _split_prompt(PROMPT_DIR / "v2.md")

    assert front_matter["version"] == 2
    assert front_matter["variables"] == ["node_id", "question", "context"]


def test_v2_schema_requires_contract_answer_fields_when_loaded():
    schema = json.loads((PROMPT_DIR / "schema_v2.json").read_text())

    assert schema["required"] == [
        "answer",
        "is_knowledge_sufficient",
        "missing_information",
        "citations",
    ]


def test_v2_schema_requires_contract_citation_fields_when_loaded():
    schema = json.loads((PROMPT_DIR / "schema_v2.json").read_text())
    citation = schema["properties"]["citations"]["items"]

    assert citation["required"] == ["knowledge_item_id", "version", "page_or_section", "quote"]
    assert citation["additionalProperties"] is False


def test_v1_schema_keeps_doc_id_citations_when_v2_is_active():
    schema = json.loads((PROMPT_DIR / "schema.json").read_text())
    citation = schema["properties"]["citations"]["items"]

    assert citation["required"] == ["doc_id", "page_or_section", "quote"]
