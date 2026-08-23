"""Ollama loopback LLM provider implementation."""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Set

from handoff.providers.base import (
    LLMProvider,
    MalformedResponseError,
    ModelMissingError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_TIMEOUT = 30.0


class OllamaProvider(LLMProvider):
    """Provider connecting to an Ollama server on loopback."""

    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_URL,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        keep_alive: int | str = 0,
        provider_name: str = "ollama",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.keep_alive = keep_alive
        self.provider_name = provider_name

    def _post(self, path: str, payload: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        to = timeout or self.timeout
        try:
            with urllib.request.urlopen(req, timeout=to) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise ModelMissingError(
                    f"Model or endpoint not found on {self.provider_name}: {exc}",
                    provider_name=self.provider_name,
                    status_code=404,
                ) from exc
            if exc.code in (408, 504):
                raise ProviderTimeoutError(
                    f"Request timed out on {self.provider_name} (HTTP {exc.code})",
                    provider_name=self.provider_name,
                    status_code=exc.code,
                ) from exc
            raise ProviderUnavailableError(
                f"HTTP {exc.code} error from {self.provider_name}: {exc}",
                provider_name=self.provider_name,
                status_code=exc.code,
            ) from exc
        except (urllib.error.URLError, OSError, socket.timeout, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(exc).lower():
                raise ProviderTimeoutError(
                    f"Connection timed out to {self.provider_name} at {self.base_url}",
                    provider_name=self.provider_name,
                ) from exc
            raise ProviderUnavailableError(
                f"Cannot reach {self.provider_name} at {self.base_url}: {exc}",
                provider_name=self.provider_name,
            ) from exc
        except json.JSONDecodeError as exc:
            raise MalformedResponseError(
                f"Invalid JSON response from {self.provider_name}: {exc}",
                provider_name=self.provider_name,
            ) from exc

    def generate(
        self,
        model: str,
        prompt: str,
        *,
        json_mode: bool = False,
        hint: str = "",
    ) -> str:
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": self.keep_alive,
        }
        if json_mode:
            payload["format"] = "json"
        if hint:
            payload["system"] = hint

        resp = self._post("/api/generate", payload)
        if not isinstance(resp, dict) or "response" not in resp:
            raise MalformedResponseError(
                f"Expected 'response' field in output from {self.provider_name}",
                provider_name=self.provider_name,
                model=model,
            )
        return str(resp["response"])

    def embed(self, model: str, texts: List[str]) -> List[List[float]]:
        payload = {
            "model": model,
            "input": texts,
            "keep_alive": self.keep_alive,
        }
        try:
            resp = self._post("/api/embed", payload)
            if "embeddings" in resp and isinstance(resp["embeddings"], list):
                return resp["embeddings"]
        except (ProviderError, urllib.error.HTTPError):
            pass

        # Fallback to single/batch /api/embeddings endpoint
        embeddings: List[List[float]] = []
        for text in texts:
            resp = self._post("/api/embeddings", {"model": model, "prompt": text, "keep_alive": self.keep_alive})
            if "embedding" in resp and isinstance(resp["embedding"], list):
                embeddings.append(resp["embedding"])
            else:
                raise MalformedResponseError(
                    f"Unexpected embeddings response from {self.provider_name}",
                    provider_name=self.provider_name,
                    model=model,
                )
        return embeddings

    def probe_models(self) -> Set[str]:
        url = f"{self.base_url}/api/tags"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                payload = json.loads(raw)
        except (urllib.error.URLError, OSError, socket.timeout, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(exc).lower():
                raise ProviderTimeoutError(
                    f"Probe timed out to {self.provider_name} at {self.base_url}",
                    provider_name=self.provider_name,
                ) from exc
            raise ProviderUnavailableError(
                f"Cannot probe {self.provider_name} at {self.base_url}: {exc}",
                provider_name=self.provider_name,
            ) from exc
        except json.JSONDecodeError as exc:
            raise MalformedResponseError(
                f"Invalid JSON in probe response from {self.provider_name}: {exc}",
                provider_name=self.provider_name,
            ) from exc

        models = payload.get("models", [])
        if not isinstance(models, list):
            return set()
        return {m["name"] for m in models if isinstance(m, dict) and "name" in m}
