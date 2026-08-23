"""Unit tests for the LLM providers layer."""
from __future__ import annotations

import io
import json
import socket
import unittest
import urllib.error
from unittest import mock

from handoff.providers.base import (
    LLMProvider,
    MalformedResponseError,
    ModelMissingError,
    ProviderError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from handoff.providers.deterministic import DeterministicProvider
from handoff.providers.ollama import OllamaProvider


class _FakeHTTPResponse:
    def __init__(self, data: str | bytes, status: int = 200):
        self._data = data.encode("utf-8") if isinstance(data, str) else data
        self.status = status

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class TestProvidersProtocol(unittest.TestCase):
    def test_protocol_conformance(self) -> None:
        det = DeterministicProvider()
        ollama = OllamaProvider()
        self.assertIsInstance(det, LLMProvider)
        self.assertIsInstance(ollama, LLMProvider)


class TestDeterministicProvider(unittest.TestCase):
    def setUp(self) -> None:
        self.provider = DeterministicProvider()

    def test_embeddings_stable_and_normalized(self) -> None:
        texts = ["hello world", "handoff testing"]
        vectors = self.provider.embed("deterministic", texts)
        self.assertEqual(len(vectors), 2)
        self.assertEqual(len(vectors[0]), 64)
        norm_sq = sum(v * v for v in vectors[0])
        self.assertAlmostEqual(norm_sq, 1.0, places=4)

    def test_generate_extract(self) -> None:
        prompt = "CONVERSATION EXCERPT: USER: We will launch next Tuesday."
        res = self.provider.generate("deterministic", prompt, json_mode=True, hint="stage:extract")
        data = json.loads(res)
        self.assertIsInstance(data, list)
        self.assertEqual(data[0]["kind"], "fact")
        self.assertIn("USER: We will launch next Tuesday.", data[0]["text"])

    def test_generate_synthesize(self) -> None:
        prompt = ">> Fact one\n>> Fact two"
        res = self.provider.generate("deterministic", prompt, hint="stage:synthesize")
        self.assertIn("## The user", res)
        self.assertIn("## Goal", res)
        self.assertIn("- Fact one", res)

    def test_probe_models(self) -> None:
        models = self.provider.probe_models()
        self.assertIn("deterministic", models)


class TestOllamaProvider(unittest.TestCase):
    def setUp(self) -> None:
        self.provider = OllamaProvider(base_url="http://127.0.0.1:11434", timeout=5.0)

    def test_generate_success(self) -> None:
        fake_body = json.dumps({"response": "Generated content from model."})
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(fake_body)):
            result = self.provider.generate("ornith:1.5-35b", "Write a summary.")
        self.assertEqual(result, "Generated content from model.")

    def test_embed_api_embed_success(self) -> None:
        fake_body = json.dumps({"embeddings": [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]})
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(fake_body)):
            vectors = self.provider.embed("nomic-embed", ["text1", "text2"])
        self.assertEqual(len(vectors), 2)
        self.assertEqual(vectors[0], [0.1, 0.2, 0.3])

    def test_probe_models_success(self) -> None:
        fake_body = json.dumps({"models": [{"name": "ornith:1.5-35b"}, {"name": "gemma4:12b"}]})
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(fake_body)):
            models = self.provider.probe_models()
        self.assertEqual(models, {"ornith:1.5-35b", "gemma4:12b"})

    def test_connection_error_translates_to_unavailable(self) -> None:
        error = urllib.error.URLError(OSError("Connection refused"))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(ProviderUnavailableError):
                self.provider.generate("ornith:1.5-35b", "Hello")

    def test_timeout_translates_to_provider_timeout(self) -> None:
        error = urllib.error.URLError(socket.timeout("timed out"))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(ProviderTimeoutError):
                self.provider.generate("ornith:1.5-35b", "Hello")

    def test_http_404_translates_to_model_missing(self) -> None:
        error = urllib.error.HTTPError(
            url="http://127.0.0.1:11434/api/generate",
            code=404,
            msg="Not Found",
            hdrs={},
            fp=io.BytesIO(b"model not found"),
        )
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(ModelMissingError):
                self.provider.generate("nonexistent:model", "Hello")

    def test_malformed_json_translates_to_malformed_response(self) -> None:
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse("not json!")):
            with self.assertRaises(MalformedResponseError):
                self.provider.generate("ornith:1.5-35b", "Hello")


if __name__ == "__main__":
    unittest.main()
