"""The prompt and models RAG Core runs, read from the repository's registries.

`prompts/registry.yaml` names the active prompt version and model role of each
task, and `models/manifest.yaml` names the model of each role.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from offline_rag.rag.infrastructure.errors import ModelRegistryUnavailableError


@dataclass(frozen=True, kw_only=True)
class RegisteredModel:
    """A model of the manifest.

    Attributes:
        name: The model as its runtime names it, such as `embeddinggemma:300m`.
        digest: The digest of the tested weights, for the logs.
        params: The model's default parameters.
    """

    name: str
    digest: str
    params: dict[str, Any]


@dataclass(frozen=True, kw_only=True)
class RegisteredPrompt:
    """The active prompt of one task and the model it runs on.

    Attributes:
        task: The task name, such as `question_answering`.
        version: The active prompt version.
        body: The prompt text with its `{variables}`, without its front matter.
        model: The model of the task, with the task's parameter overrides applied.
        output_schema: The JSON Schema of the answer, or None for a text task.
    """

    task: str
    version: int
    body: str
    model: RegisteredModel
    output_schema: dict[str, Any] | None


def load_model(*, role: str, model_manifest_path: Path) -> RegisteredModel:
    """Return the chosen model of `role`.

    Raises:
        ModelRegistryUnavailableError: The manifest is unreadable or has no chosen
            model for the role.
    """
    try:
        manifest = yaml.safe_load(model_manifest_path.read_text(encoding="utf-8"))
        entry = next(
            entry
            for entry in manifest["models"]
            if entry["role"] == role and entry["status"] == "chosen"
        )
        name = f"{entry['name']}:{entry['tag']}"
        digest = str(entry.get("digest") or "")
        params = dict(entry.get("default_params") or {})
    except (OSError, KeyError, StopIteration, TypeError, yaml.YAMLError) as error:
        raise ModelRegistryUnavailableError(role) from error
    return RegisteredModel(name=name, digest=digest, params=params)


def load_registered_prompt(
    *, task: str, prompts_dir: Path, model_manifest_path: Path
) -> RegisteredPrompt:
    """Return the active prompt of `task` and its model.

    Raises:
        ModelRegistryUnavailableError: A file is missing, or the task or its model role
            is not registered.
    """
    try:
        registry = yaml.safe_load((prompts_dir / "registry.yaml").read_text(encoding="utf-8"))
        entry = next(entry for entry in registry["tasks"] if entry["task"] == task)
        version = int(entry["active_version"])
        prompt_text = (prompts_dir / task / f"v{version}.md").read_text(encoding="utf-8")
        _, _front_matter, body = prompt_text.split("---\n", 2)
        schema_path = entry.get("output_schema")
        output_schema = (
            json.loads((prompts_dir.parent / schema_path).read_text(encoding="utf-8"))
            if schema_path
            else None
        )
        model_role = entry["model_role"]
    except (OSError, KeyError, StopIteration, ValueError, yaml.YAMLError) as error:
        raise ModelRegistryUnavailableError(task) from error
    model = load_model(role=model_role, model_manifest_path=model_manifest_path)
    return RegisteredPrompt(
        task=task,
        version=version,
        body=body.strip(),
        model=RegisteredModel(
            name=model.name,
            digest=model.digest,
            params={**model.params, **(entry.get("params") or {})},
        ),
        output_schema=output_schema,
    )
