"""Unit tests for the remote OpenAI-compatible provider and security policy."""
from __future__ import annotations

import http.server
import json
import os
import socket
import threading
import unittest
from typing import Any, Dict

from handoff.providers.base import (
    MalformedResponseError,
    ModelMissingError,
    ProviderError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from handoff.providers.openai_compat import OpenAICompatProvider
from handoff.providers.security import (
    NoRedirectHandler,
    SecurityError,
    _DNSPolicy,
    _DNSResult,
    resolve_and_pin,
    resolve_secret,
)


class _MockHandler(http.server.BaseHTTPRequestHandler):
    routes: Dict[str, Any] = {}

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method: str):
        content_len = int(self.headers.get("Content-Length", 0))
        self.request_body = self.rfile.read(content_len) if content_len > 0 else b""
        path = self.path.split("?")[0]
        key = f"{method}:{path}"
        if key in self.routes:
            handler = self.routes[key]
            handler(self)
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not Found")

    def send_json(self, status: int, data: Any, headers: Dict[str, str] | None = None) -> None:
        body = json.dumps(data).encode("utf-8") if not isinstance(data, (bytes, bytearray)) else data
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


class MockServerBase(unittest.TestCase):
    server: http.server.HTTPServer
    server_thread: threading.Thread
    port: int
    base_url: str

    @classmethod
    def setUpClass(cls):
        _MockHandler.routes = {}
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), _MockHandler)
        cls.port = cls.server.server_port
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def route(self, method: str, path: str, fn):
        _MockHandler.routes[f"{method}:{path}"] = fn


class TestSecurityPolicy(unittest.TestCase):
    def test_secret_resolution(self):
        os.environ["TEST_SECRET_KEY"] = "secret-12345"
        self.assertEqual(resolve_secret("env:TEST_SECRET_KEY"), "secret-12345")

        with self.assertRaises(SecurityError):
            resolve_secret("plain_password")

        with self.assertRaises(SecurityError):
            resolve_secret("env:NON_EXISTENT_VAR_XYZ")

        os.environ["EMPTY_VAR"] = ""
        with self.assertRaises(SecurityError):
            resolve_secret("env:EMPTY_VAR")

    def test_lan_rejection_when_not_allowed(self):
        with self.assertRaises(SecurityError):
            resolve_and_pin("192.168.1.50", allow_lan=False)

    def test_lan_allowed_when_flag_set(self):
        res = resolve_and_pin("192.168.1.50", allow_lan=True)
        self.assertEqual(res.addr, "192.168.1.50")

    def test_mixed_dns_rejected(self):
        results = [
            _DNSResult("host.example", socket.AF_INET, "8.8.8.8"),
            _DNSResult("host.example", socket.AF_INET, "127.0.0.1"),
        ]
        with self.assertRaises(SecurityError):
            _DNSPolicy(allow_lan=False).validate(results)

    def test_no_redirect_handler_raises(self):
        handler = NoRedirectHandler()
        with self.assertRaises(SecurityError):
            handler.redirect_request(None, None, 301, "Moved", {}, "http://evil.com")


class TestOpenAICompatProvider(MockServerBase):
    def setUp(self):
        os.environ["TEST_KEY"] = "sk-mock-123"
        self.provider = OpenAICompatProvider(
            base_url=self.base_url,
            api_key_ref="env:TEST_KEY",
            model="gpt-4o",
            timeout=5.0,
        )

    def test_chat_completions_success(self):
        def _handle(req: _MockHandler):
            req.send_json(200, {
                "choices": [{"message": {"content": "Hello from mock OpenAI!"}}]
            })

        self.route("POST", "/chat/completions", _handle)
        res = self.provider.generate(prompt="Hi")
        self.assertEqual(res, "Hello from mock OpenAI!")

    def test_chat_completions_json_mode(self):
        captured = {}

        def _handle(req: _MockHandler):
            payload = json.loads(req.request_body.decode("utf-8"))
            captured["payload"] = payload
            req.send_json(200, {
                "choices": [{"message": {"content": '{"status": "ok"}'}}]
            })

        self.route("POST", "/chat/completions", _handle)
        res = self.provider.generate(prompt="Return JSON", json_mode=True)
        self.assertEqual(res, '{"status": "ok"}')
        self.assertEqual(captured["payload"]["response_format"], {"type": "json_object"})

    def test_embeddings_success(self):
        def _handle(req: _MockHandler):
            req.send_json(200, {
                "data": [
                    {"embedding": [0.1, 0.2, 0.3]},
                    {"embedding": [0.4, 0.5, 0.6]},
                ]
            })

        self.route("POST", "/embeddings", _handle)
        vectors = self.provider.embed(texts=["first", "second"])
        self.assertEqual(len(vectors), 2)
        self.assertEqual(vectors[0], [0.1, 0.2, 0.3])

    def test_models_probe_success(self):
        def _handle(req: _MockHandler):
            req.send_json(200, {
                "data": [{"id": "gpt-4o"}, {"id": "text-embedding-3-small"}]
            })

        self.route("GET", "/models", _handle)
        models = self.provider.probe_models()
        self.assertEqual(models, {"gpt-4o", "text-embedding-3-small"})

    def test_auth_failure_raises_provider_error(self):
        def _handle(req: _MockHandler):
            req.send_json(401, {"error": "Invalid API key"})

        self.route("POST", "/chat/completions", _handle)
        with self.assertRaises(ProviderError) as ctx:
            self.provider.generate(prompt="Hi")
        self.assertEqual(ctx.exception.status_code, 401)

    def test_429_rate_limit_with_retry_after(self):
        def _handle(req: _MockHandler):
            req.send_json(429, {"error": "Rate limit exceeded"}, headers={"Retry-After": "10"})

        self.route("POST", "/chat/completions", _handle)
        with self.assertRaises(ProviderError) as ctx:
            self.provider.generate(prompt="Hi")
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertIn("10", str(ctx.exception))

    def test_500_raises_provider_unavailable(self):
        def _handle(req: _MockHandler):
            req.send_json(500, {"error": "Server error"})

        self.route("POST", "/chat/completions", _handle)
        with self.assertRaises(ProviderUnavailableError):
            self.provider.generate(prompt="Hi")

    def test_malformed_response_raises(self):
        def _handle(req: _MockHandler):
            req.send_response(200)
            req.send_header("Content-Type", "application/json")
            req.send_header("Content-Length", "15")
            req.end_headers()
            req.wfile.write(b"not json at all")

        self.route("POST", "/chat/completions", _handle)
        with self.assertRaises(MalformedResponseError):
            self.provider.generate(prompt="Hi")


if __name__ == "__main__":
    unittest.main()
