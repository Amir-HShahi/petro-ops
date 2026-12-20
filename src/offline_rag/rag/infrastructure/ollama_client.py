"""A minimal client for the local Ollama server, which refuses any address off this machine."""

import json
import urllib.error
import urllib.request
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

from offline_rag.rag.infrastructure.errors import ModelUrlNotLocalError

_LOCAL_HOST_NAMES = {"localhost"}


def is_loopback_url(url: str) -> bool:
    """Return whether `url` points at this machine (ADR 0001: no call leaves the machine)."""
    host = urlsplit(url).hostname or ""
    if host in _LOCAL_HOST_NAMES:
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class OllamaClient:
    """Posts JSON to one local Ollama endpoint family and returns the parsed reply."""

    def __init__(self, *, base_url: str, timeout_s: int) -> None:
        """Create the client.

        Args:
            base_url: The Ollama server, such as `http://127.0.0.1:11434`.
            timeout_s: How long one request may take, including model loading.

        Raises:
            ModelUrlNotLocalError: `base_url` is not a loopback address (ADR 0001).
        """
        if not is_loopback_url(base_url):
            raise ModelUrlNotLocalError(urlsplit(base_url).hostname or base_url)
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """Send `body` to `path` and return the reply object.

        Raises:
            OSError: The server cannot be reached, timed out or answered with an error.
            ValueError: The reply is not a JSON object.
        """
        request = urllib.request.Request(
            self._base_url + path,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # URLError is an OSError, so callers catch one type for every transport failure.
        with urllib.request.urlopen(request, timeout=self._timeout_s) as response:
            reply = json.loads(response.read())
        if not isinstance(reply, dict):
            msg = "Ollama did not reply with a JSON object."
            raise ValueError(msg)  # noqa: TRY004
        return reply


def ollama_options(params: dict[str, Any]) -> dict[str, Any]:
    """Map manifest parameter names to Ollama option names."""
    names = {
        "temperature": "temperature",
        "seed": "seed",
        "context_tokens": "num_ctx",
        "max_output_tokens": "num_predict",
    }
    return {names[key]: value for key, value in params.items() if key in names}
