"""Abstract base interfaces and exception hierarchy for LLM providers."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol, Set, runtime_checkable


class ProviderError(Exception):
    """Base error for all LLM provider interactions."""

    def __init__(
        self,
        message: str,
        *,
        provider_name: str = "unknown",
        model: Optional[str] = None,
        status_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.provider_name = provider_name
        self.model = model
        self.status_code = status_code


class ProviderUnavailableError(ProviderError):
    """Raised when the provider endpoint is offline, unreachable, or refused connection."""


class ModelMissingError(ProviderError):
    """Raised when the requested model is not installed or available on the provider."""


class ProviderTimeoutError(ProviderError):
    """Raised when a request or stream exceeds the allowed time limit."""


class MalformedResponseError(ProviderError):
    """Raised when the response from the provider is not valid or truncated."""


@runtime_checkable
class LLMProvider(Protocol):
    """Protocol defining the core inference and embedding contract."""

    def generate(
        self,
        model: str,
        prompt: str,
        *,
        json_mode: bool = False,
        hint: str = "",
    ) -> str:
        """Generate text from the given model and prompt."""
        ...

    def embed(self, model: str, texts: List[str]) -> List[List[float]]:
        """Generate normalized vector embeddings for a list of strings."""
        ...

    def probe_models(self) -> Set[str]:
        """Query the provider to return available model tags/names."""
        ...
