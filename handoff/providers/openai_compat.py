"""OpenAI-compatible LLM provider implementation."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Set

from handoff.providers.base import (
    LLMProvider,
    MalformedResponseError,
    ModelMissingError,
    ProviderError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from handoff.providers.security import https_get, resolve_secret


class OpenAICompatProvider(LLMProvider):
    """Client for OpenAI-compatible chat completions and embeddings endpoints."""

    def __init__(
        self,
        base_url: str,
        api_key_ref: str,
        model: Optional[str] = None,
        timeout: float = 30.0,
        allow_lan: bool = False,
        provider_name: str = "openai_compat",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key_ref = api_key_ref
        self.model = model
        self.timeout = timeout
        self.allow_lan = allow_lan
        self.provider_name = provider_name
        self._api_key: Optional[str] = None

    def _resolve_key(self) -> str:
        if self._api_key is None:
            self._api_key = resolve_secret(self.api_key_ref)
        return self._api_key

    def _auth_header(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self._resolve_key()}"}

    def _post(self, endpoint: str, payload: Dict[str, Any]) -> Tuple[int, Dict[str, str], bytes]:
        url = f"{self.base_url}{endpoint}"
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            **self._auth_header(),
        }
        return https_get(
            url,
            method="POST",
            headers=headers,
            data=body,
            timeout=self.timeout,
            allow_lan=self.allow_lan,
        )

    def _get(self, endpoint: str) -> Tuple[int, Dict[str, str], bytes]:
        url = f"{self.base_url}{endpoint}"
        headers = self._auth_header()
        return https_get(
            url,
            method="GET",
            headers=headers,
            timeout=self.timeout,
            allow_lan=self.allow_lan,
        )

    def _parse_json(self, data: bytes) -> Dict[str, Any]:
        try:
            return json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise MalformedResponseError(
                f"Failed to parse provider response as JSON: {exc}",
                provider_name=self.provider_name,
            ) from exc

    def _raise_for_status(self, status: int, resp_headers: Dict[str, str]) -> None:
        if status in (401, 403):
            raise ProviderError(
                f"Authentication failed (status {status})",
                provider_name=self.provider_name,
                status_code=status,
            )
        if status == 404:
            raise ModelMissingError(
                "Requested resource or model not found (status 404)",
                provider_name=self.provider_name,
                status_code=404,
            )
        if status == 429:
            retry_after = resp_headers.get("Retry-After")
            detail = f"Rate limited (status 429), retry after {retry_after}" if retry_after else "Rate limited (status 429)"
            raise ProviderError(
                detail,
                provider_name=self.provider_name,
                status_code=429,
            )
        if status in (408, 504):
            raise ProviderTimeoutError(
                f"Request timed out on remote server (status {status})",
                provider_name=self.provider_name,
                status_code=status,
            )
        if 500 <= status < 600:
            raise ProviderUnavailableError(
                f"Remote provider unavailable (status {status})",
                provider_name=self.provider_name,
                status_code=status,
            )
        if status < 200 or status >= 300:
            raise ProviderError(
                f"Unexpected status code {status}",
                provider_name=self.provider_name,
                status_code=status,
            )

    def generate(
        self,
        model: Optional[str] = None,
        prompt: Optional[str] = None,
        *,
        json_mode: bool = False,
        hint: str = "",
    ) -> str:
        target_model = model or self.model
        if not target_model:
            raise MalformedResponseError("No model specified for generate()", provider_name=self.provider_name)

        messages: List[Dict[str, str]] = []
        if hint:
            messages.append({"role": "system", "content": hint})
        messages.append({"role": "user", "content": prompt or ""})

        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        status, resp_headers, data = self._post("/chat/completions", payload)
        self._raise_for_status(status, resp_headers)

        parsed = self._parse_json(data)
        try:
            return str(parsed["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise MalformedResponseError(
                f"Malformed chat completion response: {exc}",
                provider_name=self.provider_name,
                model=target_model,
            ) from exc

    def embed(self, model: Optional[str] = None, texts: Optional[List[str]] = None) -> List[List[float]]:
        target_model = model or self.model
        if not target_model:
            raise MalformedResponseError("No model specified for embed()", provider_name=self.provider_name)

        payload = {
            "model": target_model,
            "input": texts or [],
        }
        status, resp_headers, data = self._post("/embeddings", payload)
        self._raise_for_status(status, resp_headers)

        parsed = self._parse_json(data)
        try:
            vectors = [item["embedding"] for item in parsed["data"]]
            result: List[List[float]] = []
            for vec in vectors:
                if not isinstance(vec, list) or not all(isinstance(x, (int, float)) for x in vec):
                    raise MalformedResponseError("Embedding vector is not a list of floats", provider_name=self.provider_name)
                result.append([float(x) for x in vec])
            return result
        except (KeyError, IndexError, TypeError) as exc:
            raise MalformedResponseError(f"Malformed embeddings response: {exc}", provider_name=self.provider_name) from exc

    def probe_models(self) -> Set[str]:
        status, resp_headers, data = self._get("/models")
        self._raise_for_status(status, resp_headers)

        parsed = self._parse_json(data)
        try:
            items = parsed["data"]
            return {item["id"] for item in items if isinstance(item, dict) and "id" in item}
        except (KeyError, IndexError, TypeError) as exc:
            raise MalformedResponseError(f"Malformed models response: {exc}", provider_name=self.provider_name) from exc
