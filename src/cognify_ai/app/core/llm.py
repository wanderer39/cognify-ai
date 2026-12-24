"""Provider-independent LLM interface. Model-specific calls stay inside the adapters."""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol


class LLMError(Exception):
    """The provider rejected the request or returned something unusable."""


class LLMUnavailableError(LLMError):
    """A temporary failure (connection, timeout, 429, or 5xx) that is worth retrying."""


@dataclass(frozen=True)
class LLMResponse:
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class LLMProvider(Protocol):
    provider: str
    model: str

    def generate_json(self, system: str, prompt: str, schema: dict[str, Any]) -> LLMResponse:
        """Return a completion that is expected to be JSON matching ``schema``."""
        ...


class EmbeddingProvider(Protocol):
    provider: str
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per input text, in the same order."""
        ...


def _post_json(url: str, payload: dict[str, Any], timeout: float, model: str) -> Any:
    """POST to Ollama and map failures onto retryable and permanent errors."""
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"},
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        error = LLMUnavailableError if exc.code == 429 or exc.code >= 500 else LLMError
        raise error(f"Ollama returned HTTP {exc.code} for model {model}") from exc
    except OSError as exc:  # URLError, timeouts, and dropped connections
        raise LLMUnavailableError(f"Cannot reach Ollama at {url}") from exc
    except ValueError as exc:
        raise LLMError("Ollama returned an unexpected response") from exc


class OllamaProvider:
    provider = "ollama"

    def __init__(self, base_url: str, model: str, timeout: float = 120.0) -> None:
        self.model = model
        self._url = f"{base_url.rstrip('/')}/api/chat"
        self._timeout = timeout

    def generate_json(self, system: str, prompt: str, schema: dict[str, Any]) -> LLMResponse:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "format": schema,
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 4096},
        }
        body = _post_json(self._url, payload, self._timeout, self.model)

        try:
            return LLMResponse(
                content=body["message"]["content"],
                prompt_tokens=body.get("prompt_eval_count"),
                completion_tokens=body.get("eval_count"),
            )
        except (KeyError, TypeError) as exc:
            raise LLMError("Ollama returned an unexpected response") from exc


class OllamaEmbedder:
    provider = "ollama"

    def __init__(self, base_url: str, model: str, timeout: float = 120.0) -> None:
        self.model = model
        self._url = f"{base_url.rstrip('/')}/api/embed"
        self._timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        payload = {"model": self.model, "input": texts, "options": {"num_ctx": 8192}}
        body = _post_json(self._url, payload, self._timeout, self.model)

        try:
            return [[float(value) for value in vector] for vector in body["embeddings"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise LLMError("Ollama returned an unexpected response") from exc
