"""Loopback-only engine tests; runnable directly and with pytest."""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

import contextlib
import io
import json
import math
import os
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from unittest.mock import patch

import handoff.config as config
from handoff.deterministic import DeterministicLLM
from handoff.engine import (
    EngineError,
    ModelRunner,
    RAMGovernor,
    free_ram_gb,
    probe_models,
)
from handoff.pipeline import Pipeline
from handoff.sources.fixture import FIXTURE_TEXT


class FakeOllama:
    """A scripted Ollama-shaped server bound exclusively to loopback."""

    def __init__(self, behaviors=None, available=None, tags_behavior="happy"):
        self.behaviors = dict(behaviors or {})
        self.available = list(available or self.behaviors or ["test-model"])
        self.loaded: list[str] = []
        self.faults: list[str] = []
        self.requests: list[dict] = []
        self.calls: dict[str, int] = {}
        self.tags_behavior = tags_behavior
        self.inflight = 0
        self.max_inflight = 0
        self.inflight_lock = threading.Lock()
        self.slow_started = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _format, *_args):
                return

            def _record(self, body=None):
                owner.requests.append(
                    {"host": self.headers.get("Host", ""), "path": self.path, "body": body}
                )

            def _json(self, value, status=200):
                raw = json.dumps(value).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _enter_inflight(self):
                with owner.inflight_lock:
                    owner.inflight += 1
                    owner.max_inflight = max(owner.max_inflight, owner.inflight)

            def _leave_inflight(self):
                with owner.inflight_lock:
                    owner.inflight -= 1

            def do_GET(self):
                self._record()
                if self.path == "/api/tags":
                    if owner.tags_behavior == "malformed":
                        raw = b"not json"
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                    elif isinstance(owner.tags_behavior, int):
                        self._json({"error": "tags rejected"}, owner.tags_behavior)
                    else:
                        self._json({"models": [{"name": model} for model in owner.available]})
                elif self.path == "/api/ps":
                    self._json({"models": [{"name": model} for model in owner.loaded]})
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    body = {}
                self._record(body)
                if self.path == "/api/embed":
                    texts = body.get("input", [])
                    model = str(body.get("model", ""))
                    behavior = owner.behaviors.get(model, "happy")
                    self._enter_inflight()
                    try:
                        if behavior == "embed_invalid_json":
                            raw_response = b"not json"
                            self.send_response(200)
                            self.send_header("Content-Length", str(len(raw_response)))
                            self.end_headers()
                            self.wfile.write(raw_response)
                        elif behavior == "embed_empty":
                            self._json({"embeddings": [[] for _ in texts]})
                        elif behavior == "embed_ragged":
                            self._json({"embeddings": [[1.0], [1.0, 2.0]]})
                        else:
                            vectors = DeterministicLLM().embed(model, texts)
                            self._json({"embeddings": vectors})
                    finally:
                        self._leave_inflight()
                    return
                if self.path != "/api/generate":
                    self._json({"error": "not found"}, 404)
                    return
                model = str(body.get("model", ""))
                if body.get("keep_alive") == 0:
                    if model in owner.loaded:
                        owner.loaded.remove(model)
                    self._json({"done": True})
                    return
                owner.calls[model] = owner.calls.get(model, 0) + 1
                behavior = owner.faults.pop(0) if owner.faults else owner.behaviors.get(model, "happy")
                if behavior == "404_once" and owner.calls[model] > 1:
                    behavior = "happy"
                if behavior == "reset_once" and owner.calls[model] > 1:
                    behavior = "happy"
                if behavior == "empty_once" and owner.calls[model] > 1:
                    behavior = "happy"
                if behavior == "404_once":
                    self._json({"error": "missing"}, 404)
                    return
                if behavior == "always404":
                    self._json({"error": "missing"}, 404)
                    return
                if behavior == "prefill_stall":
                    time.sleep(0.35)
                    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                        self.send_response(200)
                        self.send_header("Content-Type", "application/x-ndjson")
                        self.end_headers()
                        self.wfile.write(b'{"response":"late","done":true}\n')
                        self.wfile.flush()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                if behavior == "heartbeat_stall":
                    for _ in range(8):
                        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                            self.wfile.write(b'{"status":"loading"}\n')
                            self.wfile.flush()
                        time.sleep(0.03)
                    return
                if behavior == "reset_once":
                    self.wfile.write(b'{"response":"partial"}\n')
                    self.wfile.flush()
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return
                if behavior == "stall":
                    self.wfile.write(b'{"response":"partial"}\n')
                    self.wfile.flush()
                    time.sleep(0.35)
                    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                        self.wfile.write(b'{"done":true}\n')
                        self.wfile.flush()
                    return
                if behavior in ("empty", "empty_once"):
                    self.wfile.write(b'{"response":"","done":true,"eval_count":0}\n')
                    self.wfile.flush()
                    return
                if behavior == "numeric_response":
                    self.wfile.write(b'{"response":42,"done":true}\n')
                    self.wfile.flush()
                    return
                slow = behavior == "slow"
                if slow:
                    self._enter_inflight()
                    owner.slow_started.set()
                    time.sleep(0.2)
                prompt = str(body.get("prompt", ""))
                if body.get("format") == "json":
                    text = DeterministicLLM().generate(
                        model, prompt, json_mode=True, hint="stage:extract"
                    )
                elif prompt.startswith("Create a compact handoff digest"):
                    text = DeterministicLLM().generate(
                        model, prompt, hint="stage:synthesize"
                    )
                else:
                    text = "local response"
                midpoint = max(1, len(text) // 2)
                final_row = {
                    "done": True,
                    "prompt_eval_count": 10,
                    "eval_count": 5,
                }
                if behavior == "bad_metrics":
                    final_row["eval_count"] = "five"
                rows = (
                    {"response": text[:midpoint]},
                    {"response": text[midpoint:]},
                    final_row,
                )
                for row in rows:
                    self.wfile.write(json.dumps(row).encode("utf-8") + b"\n")
                    self.wfile.flush()
                if slow:
                    self._leave_inflight()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _runner(fake: FakeOllama, prefs=None, events=None) -> ModelRunner:
    return ModelRunner(
        prefs or {"extract": list(fake.available), "synthesize": list(fake.available)},
        on_event=None if events is None else events.append,
        base_url=fake.base_url,
    )


class EngineTests(unittest.TestCase):
    def test_latest_tag_also_resolves_ollama_base_alias(self):
        with FakeOllama({"nomic-embed-text:latest": "happy"}) as fake:
            models = probe_models(fake.base_url)
        self.assertIn("nomic-embed-text:latest", models)
        self.assertIn("nomic-embed-text", models)

    def test_happy_generate_embed_chain_and_events(self):
        events = []
        with FakeOllama({"m": "happy"}) as fake, patch(
            "handoff.engine.free_ram_gb", return_value=math.inf
        ):
            runner = _runner(fake, {"extract": ["m"]}, events)
            self.assertEqual(
                runner.generate("m", "hello", hint="stage:extract"), "local response"
            )
            vectors = runner.embed("m", ["a", "b"])
            self.assertEqual(len(vectors), 2)
            self.assertEqual(runner.model_chain, ["extract=m", "select=m"])
            self.assertTrue(any("tok/s" in event.msg for event in events))

    def test_empty_retries_with_reminder(self):
        with FakeOllama({"m": "empty_once"}) as fake, patch(
            "handoff.engine.free_ram_gb", return_value=math.inf
        ):
            text = _runner(fake, {"extract": ["m"]}).generate(
                "m", "hello", hint="stage:extract"
            )
            self.assertEqual(text, "local response")
            prompts = [
                request["body"]["prompt"]
                for request in fake.requests
                if request["path"] == "/api/generate"
            ]
            self.assertIn("Reply with actual content", prompts[-1])

    def test_empty_twice_is_typed_error(self):
        with FakeOllama({"m": "empty"}) as fake, patch(
            "handoff.engine.free_ram_gb", return_value=math.inf
        ):
            with self.assertRaises(EngineError) as raised:
                _runner(fake, {"extract": ["m"]}).generate(
                    "m", "hello", hint="stage:extract"
                )
            self.assertEqual(raised.exception.kind, "empty")

    def test_missing_model_substitutes(self):
        events = []
        with FakeOllama({"installed": "happy"}, ["installed"]) as fake, patch(
            "handoff.engine.free_ram_gb", return_value=math.inf
        ):
            runner = _runner(fake, {"extract": ["missing", "installed"]}, events)
            self.assertEqual(
                runner.generate("missing", "hello", hint="stage:extract"),
                "local response",
            )
            self.assertEqual(runner.model_chain, ["extract=installed"])
            self.assertTrue(any("missing→installed" in event.msg for event in events))

    def test_http_404_reresolves_once(self):
        events = []
        with FakeOllama(
            {"stale": "404_once", "installed": "happy"}, ["stale", "installed"]
        ) as fake, patch("handoff.engine.free_ram_gb", return_value=math.inf):
            runner = _runner(fake, {"extract": ["stale", "installed"]}, events)
            self.assertEqual(
                runner.generate("stale", "hello", hint="stage:extract"),
                "local response",
            )
            self.assertEqual(runner.model_chain, ["extract=installed"])

    def test_reset_retries_once(self):
        with FakeOllama({"m": "reset_once"}) as fake, patch(
            "handoff.engine.free_ram_gb", return_value=math.inf
        ):
            self.assertEqual(
                _runner(fake, {"extract": ["m"]}).generate(
                    "m", "hello", hint="stage:extract"
                ),
                "local response",
            )
            self.assertEqual(fake.calls["m"], 2)

    def test_stall_is_typed_error(self):
        rates = {"m": (100000.0, 100000.0, 0.5)}
        with FakeOllama({"m": "stall"}) as fake, contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(config.RATES, rates, clear=True))
            stack.enter_context(patch.object(config, "MIN_DEADLINE_S", 0.2))
            stack.enter_context(patch.object(config, "DEADLINE_MARGIN", 0.001))
            with self.assertRaises(EngineError) as raised:
                _runner(fake, {"extract": ["m"]}).generate(
                    "m", "hello", hint="stage:extract"
                )
            self.assertEqual(raised.exception.kind, "stall")

    def test_heartbeat_lines_do_not_reset_liveness(self):
        rates = {"m": (100000.0, 100000.0, 0.5)}
        with FakeOllama({"m": "heartbeat_stall"}) as fake, contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(config.RATES, rates, clear=True))
            stack.enter_context(patch.object(config, "MIN_DEADLINE_S", 0.2))
            stack.enter_context(patch.object(config, "DEADLINE_MARGIN", 0.001))
            with self.assertRaises(EngineError) as raised:
                _runner(fake, {"extract": ["m"]}).generate(
                    "m", "hello", hint="stage:extract"
                )
            self.assertEqual(raised.exception.kind, "stall")

    def test_prefill_silence_is_stall_not_network(self):
        rates = {"m": (100000.0, 100000.0, 0.5)}
        with FakeOllama({"m": "prefill_stall"}) as fake, contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(config.RATES, rates, clear=True))
            stack.enter_context(patch.object(config, "MIN_DEADLINE_S", 0.2))
            stack.enter_context(patch.object(config, "DEADLINE_MARGIN", 0.001))
            with self.assertRaises(EngineError) as raised:
                _runner(fake, {"extract": ["m"]}).generate(
                    "m", "hello", hint="stage:extract"
                )
            self.assertEqual(raised.exception.kind, "stall")

    def test_ram_substitutes_smaller_and_rejects_all_big(self):
        rates = {"big": (1, 1, 10.0), "small": (1, 1, 0.5), "other": (1, 1, 8.0)}
        with FakeOllama(
            {"big": "happy", "small": "happy", "other": "happy"}
        ) as fake, patch.dict(config.RATES, rates, clear=True), patch(
            "handoff.engine.free_ram_gb", return_value=1.0
        ):
            runner = _runner(fake, {"extract": ["big", "small"]})
            self.assertEqual(
                runner.generate("big", "hello", hint="stage:extract"), "local response"
            )
            self.assertEqual(runner.model_chain, ["extract=small"])
            with self.assertRaises(EngineError) as raised:
                _runner(fake, {"extract": ["big", "other"]}).generate(
                    "big", "hello", hint="stage:extract"
                )
            self.assertEqual(raised.exception.kind, "ram")

    def test_ram_substitution_preserves_configured_preference_order(self):
        rates = {
            "too-big": (1, 1, 30.0),
            "muse": (1, 1, 21.0),
            "gemma": (1, 1, 7.0),
        }
        prefs = {"synthesize": ["too-big", "muse", "gemma"]}
        with FakeOllama(
            {"too-big": "happy", "muse": "happy", "gemma": "happy"}
        ) as fake, patch.dict(config.RATES, rates, clear=True), patch(
            "handoff.engine.free_ram_gb", return_value=25.5
        ):
            runner = _runner(fake, prefs)
            self.assertEqual(
                runner.generate("too-big", "hello", hint="stage:synthesize"),
                "local response",
            )
        self.assertEqual(runner.model_chain, ["synthesize=muse"])

    def test_governor_unloads_only_advisory_big_models(self):
        rates = {"big": (1, 1, 10.0), "embed": (1, 0, 0.3)}
        readings = iter((1.0, 20.0))
        with FakeOllama({"big": "happy", "embed": "happy"}) as fake, patch.dict(
            config.RATES, rates, clear=True
        ), patch("handoff.engine.free_ram_gb", side_effect=lambda: next(readings)):
            fake.loaded = ["big", "embed"]
            self.assertTrue(RAMGovernor(fake.base_url).make_room(10.0))
            unloads = [
                request["body"]["model"]
                for request in fake.requests
                if request["path"] == "/api/generate"
            ]
            self.assertEqual(unloads, ["big"])

    def test_governor_stops_unloading_after_clearance(self):
        rates = {"big-a": (1, 1, 10.0), "big-b": (1, 1, 9.0)}
        readings = iter((1.0, 20.0))
        with FakeOllama({"big-a": "happy", "big-b": "happy"}) as fake, patch.dict(
            config.RATES, rates, clear=True
        ), patch("handoff.engine.free_ram_gb", side_effect=lambda: next(readings)):
            fake.loaded = ["big-a", "big-b"]
            self.assertTrue(RAMGovernor(fake.base_url).make_room(10.0))
            unloads = [
                request["body"]["model"]
                for request in fake.requests
                if request["path"] == "/api/generate"
            ]
            self.assertEqual(unloads, ["big-a"])

    def test_stream_response_and_metrics_are_strict_protocol(self):
        for behavior in ("numeric_response", "bad_metrics"):
            with self.subTest(behavior=behavior), FakeOllama({"m": behavior}) as fake, patch(
                "handoff.engine.free_ram_gb", return_value=math.inf
            ):
                with self.assertRaises(EngineError) as raised:
                    _runner(fake, {"extract": ["m"]}).generate(
                        "m", "hello", hint="stage:extract"
                    )
                self.assertEqual(raised.exception.kind, "protocol")

    def test_embed_protocol_rejects_invalid_json_empty_and_ragged(self):
        cases = (
            ("embed_invalid_json", ["a"]),
            ("embed_empty", ["a"]),
            ("embed_ragged", ["a", "b"]),
        )
        for behavior, texts in cases:
            with self.subTest(behavior=behavior), FakeOllama({"m": behavior}) as fake:
                with self.assertRaises(EngineError) as raised:
                    _runner(fake).embed("m", texts)
                self.assertEqual(raised.exception.kind, "protocol")

    def test_generate_and_embed_share_one_inflight_slot(self):
        with FakeOllama({"m": "slow"}) as fake, patch(
            "handoff.engine.free_ram_gb", return_value=math.inf
        ):
            runner = _runner(fake, {"extract": ["m"]})
            errors = []

            def generate():
                try:
                    runner.generate("m", "hello", hint="stage:extract")
                except Exception as exc:
                    errors.append(exc)

            def embed():
                try:
                    runner.embed("m", ["hello"])
                except Exception as exc:
                    errors.append(exc)

            generate_thread = threading.Thread(target=generate)
            generate_thread.start()
            self.assertTrue(fake.slow_started.wait(timeout=2))
            embed_thread = threading.Thread(target=embed)
            embed_thread.start()
            generate_thread.join(timeout=3)
            embed_thread.join(timeout=3)
            self.assertFalse(errors)
            self.assertFalse(generate_thread.is_alive())
            self.assertFalse(embed_thread.is_alive())
            self.assertEqual(fake.max_inflight, 1)

    def test_privacy_all_requests_are_loopback(self):
        with FakeOllama({"m": "happy"}) as fake, patch(
            "handoff.engine.free_ram_gb", return_value=math.inf
        ):
            runner = _runner(fake, {"extract": ["m"]})
            runner.generate("m", "hello", hint="stage:extract")
            runner.embed("m", ["hello"])
            self.assertTrue(fake.requests)
            self.assertTrue(
                all(request["host"].startswith("127.0.0.1:") for request in fake.requests)
            )

    def test_free_ram_is_nonnegative_or_infinite(self):
        value = free_ram_gb()
        self.assertTrue(value >= 0 or math.isinf(value))

    def test_golden_pipeline(self):
        prefs = {
            "select": ["embed"],
            "extract": ["extract"],
            "synthesize": ["synthesize"],
        }
        with FakeOllama(
            {"embed": "happy", "extract": "happy", "synthesize": "happy"}
        ) as fake, patch("handoff.engine.free_ram_gb", return_value=math.inf):
            markdown = Pipeline(
                ModelRunner(prefs, base_url=fake.base_url), prefs, 12000, "chatgpt"
            ).run(FIXTURE_TEXT).markdown
        golden = Path(__file__).with_name("golden") / "capsule_chatgpt.md"
        if os.environ.get("HANDOFF_UPDATE_GOLDENS") == "1":
            golden.parent.mkdir(exist_ok=True)
            golden.write_text(markdown, encoding="utf-8")
        self.assertEqual(markdown, golden.read_text(encoding="utf-8").rstrip("\n"))

    def test_pipeline_synthesize_404_falls_back_to_deterministic(self):
        prefs = {
            "select": ["embed"],
            "extract": ["extract"],
            "synthesize": ["synthesize"],
        }
        with FakeOllama(
            {"embed": "happy", "extract": "happy", "synthesize": "always404"}
        ) as fake, patch("handoff.engine.free_ram_gb", return_value=math.inf):
            capsule = Pipeline(
                ModelRunner(prefs, base_url=fake.base_url), prefs, 12000, "chatgpt"
            ).run(FIXTURE_TEXT)
        self.assertTrue(capsule.degraded)
        self.assertIn("synthesize=deterministic", capsule.model_chain)
        self.assertTrue(
            any(
                warning == "stage synthesize fell back to deterministic synthesis (engine: missing)"
                for warning in capsule.warnings
            )
        )
        golden = Path(__file__).with_name("golden") / "capsule_chatgpt.md"
        self.assertEqual(
            capsule.markdown, golden.read_text(encoding="utf-8").rstrip("\n")
        )


if __name__ == "__main__":
    unittest.main()
