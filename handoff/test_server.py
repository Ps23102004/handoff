"""Loopback API acceptance tests; runnable directly or with pytest."""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

if __package__ in (None, ""):
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from unittest.mock import patch

from handoff.deterministic import DeterministicLLM
import handoff.server as server_module
from handoff.server import AppState, make_server
from handoff.sources import parse_conversations
from handoff.sources.fixture import FIXTURE_TEXT


def deterministic_factory(_prefs, _on_event):
    return DeterministicLLM()


class ServerHarness:
    def __init__(self, factory=deterministic_factory):
        self.httpd = make_server(0, factory)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def request(self, path, *, method="GET", body=None, headers=None):
        request = urllib.request.Request(
            self.base + path, data=body, method=method, headers=headers or {}
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.headers, exc.read()
            finally:
                exc.close()

    def json(self, path, *, method="GET", payload=None, raw=None):
        body = raw
        headers = {}
        if payload is not None:
            body = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        status, _, data = self.request(path, method=method, body=body, headers=headers)
        return status, json.loads(data)


class BlockingLLM(DeterministicLLM):
    def __init__(self, started, release):
        self.started = started
        self.release = release

    def embed(self, model, texts):
        self.started.set()
        self.release.wait(timeout=4)
        return super().embed(model, texts)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.server = ServerHarness()

    def tearDown(self):
        self.server.close()

    def parse_fixture(self):
        status, parsed = self.server.json(
            "/api/parse", method="POST", raw=FIXTURE_TEXT.encode()
        )
        self.assertEqual(status, 200)
        return parsed

    def test_health_shape_and_loopback_binding(self):
        self.assertEqual(self.server.httpd.server_address[0], "127.0.0.1")
        status, health = self.server.json("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertIsInstance(health["ollama"], bool)
        self.assertIsInstance(health["models"], list)
        self.assertIn("free_ram_gb", health)

    def test_health_has_a_total_deadline_when_probes_stall(self):
        def stalled_models(*_args, **_kwargs):
            time.sleep(3)
            return set()

        def stalled_ram(*_args, **_kwargs):
            time.sleep(3)
            return float("inf")

        with patch("handoff.server.probe_models", side_effect=stalled_models), patch(
            "handoff.server.free_ram_gb", side_effect=stalled_ram
        ):
            started = time.monotonic()
            status, health = self.server.json("/api/health")
            elapsed = time.monotonic() - started
        self.assertEqual(status, 200)
        self.assertLess(elapsed, 2.5)
        self.assertTrue(health["ok"])

    def test_late_health_generation_cannot_overwrite_newer_snapshot(self):
        state = AppState()
        first_started = threading.Event()
        release_first = threading.Event()
        calls = 0
        calls_lock = threading.Lock()

        def ordered_models(*_args, **_kwargs):
            nonlocal calls
            with calls_lock:
                calls += 1
                call = calls
            if call == 1:
                first_started.set()
                release_first.wait(timeout=2)
                return {"stale-model"}
            return {"fresh-model"}

        with patch("handoff.server.HEALTH_DEADLINE_S", 0.05), patch(
            "handoff.server.HEALTH_CACHE_S", 0
        ), patch("handoff.server.probe_models", side_effect=ordered_models), patch(
            "handoff.server.free_ram_gb", return_value=8.0
        ):
            _, first_models, _, _ = state.health_snapshot()
            self.assertTrue(first_started.wait(timeout=1))
            for _ in range(20):
                with state.health_lock:
                    refreshing = state.health_refreshing
                if not refreshing:
                    break
                time.sleep(0.01)
            self.assertFalse(refreshing)
            _, second_models, _, _ = state.health_snapshot()
            self.assertEqual(second_models, ["fresh-model"])
            release_first.set()
            time.sleep(0.1)
        self.assertNotIn("stale-model", state.health_models)
        self.assertEqual(state.health_models, ["fresh-model"])
        self.assertGreaterEqual(state.health_generation, 2)

    def test_ollama_url_is_strictly_loopback_and_hostile_config_sends_no_traffic(self):
        accepted = {
            "http://127.0.0.1:11434/": "http://127.0.0.1:11434",
            "https://localhost:443": "https://localhost:443",
            "http://[::1]:11434": "http://[::1]:11434",
        }
        for raw, expected in accepted.items():
            with self.subTest(raw=raw), patch.dict(
                os.environ, {"HANDOFF_OLLAMA_URL": raw}
            ):
                self.assertEqual(server_module._base_url(), expected)

        rejected = (
            "http://evil.example:11434",
            "http://127.0.0.1.evil.example:11434",
            "ftp://localhost:11434",
            "http://user@localhost:11434",
            "http://localhost:11434/api",
        )
        for raw in rejected:
            with self.subTest(raw=raw), patch.dict(
                os.environ, {"HANDOFF_OLLAMA_URL": raw}
            ):
                with self.assertRaisesRegex(ValueError, "loopback|127.0.0.1"):
                    server_module._base_url()

        with patch.dict(
            os.environ, {"HANDOFF_OLLAMA_URL": "http://evil.example:11434"}
        ), patch("handoff.server.probe_models") as probe:
            status, health = self.server.json("/api/health")
        self.assertEqual(status, 200)
        self.assertFalse(health["ollama"])
        self.assertEqual(health["models"], [])
        self.assertIn("127.0.0.1", health["config_error"])
        probe.assert_not_called()

    def test_hostile_ollama_url_degrades_default_runner_but_not_injected_fake(self):
        hostile = {"HANDOFF_OLLAMA_URL": "http://evil.example:11434"}
        with patch.dict(os.environ, hostile), patch("handoff.server.ModelRunner") as runner:
            default_server = ServerHarness(factory=None)
            try:
                status, parsed = default_server.json(
                    "/api/parse", method="POST", raw=FIXTURE_TEXT.encode()
                )
                self.assertEqual(status, 200)
                status, started = default_server.json(
                    "/api/run",
                    method="POST",
                    payload={
                        "parse_token": parsed["parse_token"],
                        "target": "generic",
                        "budget": 4000,
                        "fast": False,
                    },
                )
                self.assertEqual(status, 202)
                for _ in range(40):
                    _, result = default_server.json(
                        f"/api/runs/{started['run_id']}"
                    )
                    if result["state"] in ("done", "error"):
                        break
                    time.sleep(0.02)
                self.assertEqual(result["state"], "done")
                self.assertTrue(result["capsule"]["degraded"])
                self.assertEqual(
                    result["capsule"]["model_chain"],
                    [
                        "select=deterministic",
                        "extract=deterministic",
                        "synthesize=deterministic",
                    ],
                )
                self.assertTrue(
                    any(
                        "invalid HANDOFF_OLLAMA_URL" in warning
                        and "deterministic fallback" in warning
                        for warning in result["capsule"]["warnings"]
                    )
                )
                runner.assert_not_called()
            finally:
                default_server.close()

            parsed = self.parse_fixture()
            status, _ = self.server.json(
                "/api/run",
                method="POST",
                payload={
                    "parse_token": parsed["parse_token"],
                    "target": "generic",
                    "budget": 4000,
                    "fast": False,
                },
            )
            self.assertEqual(status, 202)

    def test_parse_lists_conversations_and_returns_reusable_token(self):
        parsed = self.parse_fixture()
        self.assertEqual(parsed["kind"], "fixture")
        self.assertTrue(parsed["parse_token"])
        self.assertEqual(len(parsed["conversations"]), 1)
        summary = parsed["conversations"][0]
        self.assertEqual(summary["id"], "fixture-0")
        self.assertGreater(summary["turns"], 10)
        self.assertGreater(summary["approx_tokens"], 0)

    def test_run_poll_capsule_savings_and_download(self):
        parsed = self.parse_fixture()
        status, started = self.server.json(
            "/api/run",
            method="POST",
            payload={
                "parse_token": parsed["parse_token"],
                "conv_id": "fixture-0",
                "target": "chatgpt",
                "budget": 12000,
                "fast": False,
            },
        )
        self.assertEqual(status, 202)
        run_id = started["run_id"]
        result = None
        for _ in range(60):
            status, result = self.server.json(f"/api/runs/{run_id}")
            self.assertEqual(status, 200)
            if result["state"] == "done":
                break
            time.sleep(0.05)
        self.assertEqual(result["state"], "done")
        capsule = result["capsule"]
        self.assertIn("# Context capsule", capsule["markdown"])
        self.assertEqual(
            capsule["savings_pct"],
            round(100 * (1 - capsule["approx_tokens_out"] / capsule["approx_tokens_in"])),
        )
        self.assertTrue(result["events"])
        cursor = result["cursor"]
        _, delta = self.server.json(f"/api/runs/{run_id}?after={cursor}")
        self.assertEqual(delta["events"], [])
        status, headers, body = self.server.request(f"/api/download/{run_id}")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertEqual(body.decode().rstrip(), capsule["markdown"])
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_run_data_requires_exactly_one_nonempty_strictly_typed_source(self):
        valid = base64.b64encode(b"USER: Ship alpha.").decode()
        invalid_payloads = (
            {},
            {"parse_token": "", "data_b64": valid},
            {"parse_token": 0},
            {"parse_token": ""},
            {"data_b64": 0},
            {"data_b64": ""},
        )
        for source_fields in invalid_payloads:
            with self.subTest(source_fields=source_fields):
                status, result = self.server.json(
                    "/api/run",
                    method="POST",
                    payload={
                        **source_fields,
                        "target": "generic",
                        "budget": 4000,
                        "fast": False,
                    },
                )
                self.assertEqual(status, 400)
                self.assertIn("error", result)

    def test_budget_defaults_64k_accepts_72k_and_rejects_above_max(self):
        parsed = self.parse_fixture()
        base = {
            "parse_token": parsed["parse_token"],
            "conv_id": "fixture-0",
            "target": "generic",
            "fast": False,
        }
        status, started = self.server.json(
            "/api/run", method="POST", payload={**base, "budget": 72000}
        )
        self.assertEqual(status, 202)
        for _ in range(60):
            _, result = self.server.json(f"/api/runs/{started['run_id']}")
            if result["state"] == "done":
                break
            time.sleep(0.05)
        self.assertEqual(result["state"], "done")

        real_pipeline = server_module.Pipeline
        captured = []

        def capture_pipeline(*args, **kwargs):
            captured.append(kwargs["budget"])
            return real_pipeline(*args, **kwargs)

        with patch.object(server_module, "Pipeline", side_effect=capture_pipeline):
            status, defaulted = self.server.json(
                "/api/run", method="POST", payload=base
            )
            self.assertEqual(status, 202)
            for _ in range(60):
                _, result = self.server.json(f"/api/runs/{defaulted['run_id']}")
                if result["state"] == "done":
                    break
                time.sleep(0.05)
        self.assertEqual(result["state"], "done")
        self.assertEqual(captured, [64000])

        status, rejected = self.server.json(
            "/api/run", method="POST", payload={**base, "budget": 72001}
        )
        self.assertEqual(status, 400)
        self.assertIn("72000", rejected["error"])

    def test_second_concurrent_run_is_409(self):
        self.server.close()
        started = threading.Event()
        release = threading.Event()
        self.server = ServerHarness(lambda _prefs, _event: BlockingLLM(started, release))
        parsed = self.parse_fixture()
        payload = {
            "parse_token": parsed["parse_token"],
            "target": "generic",
            "budget": 12000,
            "fast": False,
        }
        status, _ = self.server.json("/api/run", method="POST", payload=payload)
        self.assertEqual(status, 202)
        self.assertTrue(started.wait(timeout=2))
        status, error = self.server.json("/api/run", method="POST", payload=payload)
        self.assertEqual(status, 409)
        self.assertIn("already active", error["error"])
        release.set()

    def test_data_b64_and_all_conversations_merge(self):
        raw = json.dumps(
            [
                {
                    "uuid": "one",
                    "name": "One",
                    "chat_messages": [{"sender": "human", "text": "Use alpha for launch."}],
                },
                {
                    "uuid": "two",
                    "name": "Two",
                    "chat_messages": [{"sender": "human", "text": "Keep beta for release."}],
                },
            ]
        ).encode()
        conversations = parse_conversations(raw, "claude_export")
        expected_tokens = sum(conv.approx_tokens for conv in conversations)
        status, started = self.server.json(
            "/api/run",
            method="POST",
            payload={
                "data_b64": base64.b64encode(raw).decode(),
                "conv_id": "all",
                "target": "generic",
                "budget": 4000,
                "fast": False,
            },
        )
        self.assertEqual(status, 202)
        for _ in range(60):
            _, result = self.server.json(f"/api/runs/{started['run_id']}")
            if result["state"] == "done":
                break
            time.sleep(0.05)
        self.assertEqual(result["state"], "done")
        self.assertEqual(result["capsule"]["approx_tokens_in"], expected_tokens)

    def test_cancel_is_cooperative_at_pipeline_boundary(self):
        self.server.close()
        started = threading.Event()
        release = threading.Event()
        self.server = ServerHarness(lambda _prefs, _event: BlockingLLM(started, release))
        parsed = self.parse_fixture()
        status, run = self.server.json(
            "/api/run",
            method="POST",
            payload={
                "parse_token": parsed["parse_token"],
                "target": "generic",
                "budget": 12000,
                "fast": False,
            },
        )
        self.assertEqual(status, 202)
        self.assertTrue(started.wait(timeout=2))
        status, cancelled = self.server.json(
            f"/api/runs/{run['run_id']}/cancel", method="POST", payload={}
        )
        self.assertEqual(status, 200)
        self.assertTrue(cancelled["ok"])
        release.set()
        for _ in range(60):
            _, result = self.server.json(f"/api/runs/{run['run_id']}")
            if result["state"] == "cancelled":
                break
            time.sleep(0.05)
        self.assertEqual(result["state"], "cancelled")

    def test_unknown_run_and_static_traversal_are_blocked(self):
        status, error = self.server.json("/api/runs/does-not-exist")
        self.assertEqual(status, 404)
        self.assertEqual(error["error"], "run not found")
        status, _, _ = self.server.request("/static/../models.py")
        self.assertIn(status, (403, 404))

    def test_host_origin_referer_and_json_content_type_are_enforced(self):
        status, _, body = self.server.request("/", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("forbidden host", body.decode())

        payload = json.dumps(
            {
                "data_b64": base64.b64encode(b"USER: Ship alpha.").decode(),
                "target": "generic",
                "budget": 4000,
                "fast": True,
            }
        ).encode()
        status, _, body = self.server.request(
            "/api/run",
            method="POST",
            body=payload,
            headers={"Origin": "https://evil.example", "Content-Type": "text/plain"},
        )
        self.assertEqual(status, 403)
        self.assertIn("forbidden origin", body.decode())

        status, _, body = self.server.request(
            "/api/parse",
            method="POST",
            body=b"USER: Ship alpha.",
            headers={"Referer": "https://evil.example/page"},
        )
        self.assertEqual(status, 403)
        self.assertIn("forbidden origin", body.decode())

        status, _, body = self.server.request(
            "/api/run", method="POST", body=payload
        )
        self.assertEqual(status, 415)
        self.assertIn("application/json", body.decode())

        status, _, body = self.server.request(
            "/api/runs/does-not-exist/cancel", method="POST", body=b"{}"
        )
        self.assertEqual(status, 415)
        self.assertIn("application/json", body.decode())

    def test_upload_cache_is_bounded_and_entries_expire(self):
        first = b"USER: First cached conversation."
        second = b"USER: Second cached conversation."
        with patch(
            "handoff.server.MAX_UPLOAD_CACHE_BYTES", max(len(first), len(second)) + 1
        ):
            status, parsed_first = self.server.json(
                "/api/parse", method="POST", raw=first
            )
            self.assertEqual(status, 200)
            status, parsed_second = self.server.json(
                "/api/parse", method="POST", raw=second
            )
            self.assertEqual(status, 200)
            status, error = self.server.json(
                "/api/run",
                method="POST",
                payload={
                    "parse_token": parsed_first["parse_token"],
                    "target": "generic",
                    "budget": 4000,
                    "fast": False,
                },
            )
            self.assertEqual(status, 400)
            self.assertIn("unknown parse_token", error["error"])
            self.assertIsNotNone(
                self.server.httpd.RequestHandlerClass.state.get_upload(
                    parsed_second["parse_token"]
                )
            )
            self.assertEqual(
                self.server.httpd.RequestHandlerClass.state.upload_bytes, len(second)
            )

        with patch("handoff.server.UPLOAD_TTL_S", 0):
            status, parsed = self.server.json(
                "/api/parse", method="POST", raw=b"USER: Expire me."
            )
            self.assertEqual(status, 200)
            self.assertIsNone(
                self.server.httpd.RequestHandlerClass.state.get_upload(
                    parsed["parse_token"]
                )
            )
            self.assertEqual(
                self.server.httpd.RequestHandlerClass.state.upload_bytes, 0
            )

    def test_upload_cache_caps_tiny_entry_count_and_tracks_bytes(self):
        state = AppState()
        payloads = [f"tiny-{index}".encode() for index in range(5)]
        with patch("handoff.server.MAX_UPLOAD_CACHE_ENTRIES", 3), patch(
            "handoff.server.MAX_UPLOAD_CACHE_BYTES", 1024
        ):
            tokens = [state.store_upload(payload) for payload in payloads]
        self.assertEqual(len(state.uploads), 3)
        self.assertIsNone(state.get_upload(tokens[0]))
        self.assertIsNone(state.get_upload(tokens[1]))
        self.assertEqual(
            state.upload_bytes, sum(len(payload) for payload in payloads[-3:])
        )
        self.assertEqual(
            [state.get_upload(token) for token in tokens[-3:]], payloads[-3:]
        )

    def test_ui_contains_reset_responsive_and_accessibility_contracts(self):
        html = (Path(__file__).resolve().parent / "static" / "index.html").read_text()
        self.assertIn(".drop{display:block;width:100%", html)
        self.assertNotIn('<label class="drop"', html)
        self.assertIn('role="tablist"', html)
        self.assertIn('aria-selected="true"', html)
        self.assertIn('aria-pressed="true"', html)
        self.assertIn('<label for="budget">', html)
        self.assertIn('id="budget-label">64k', html)
        self.assertIn('max="72000" step="1000" value="64000"', html)
        self.assertIn('id="events" role="status" aria-live="polite"', html)
        reset = html.split("function clearParsedState()", 1)[1].split(
            "async function parseBytes", 1
        )[0]
        for required in (
            "state.parseToken=null",
            "state.conversations=[]",
            "state.markdown=''",
            "$('#run').disabled=true",
            "$('#result').classList.add('hidden')",
            "$('#download').removeAttribute('href')",
        ):
            self.assertIn(required, reset)
        self.assertNotIn("bytes:null", html)
        self.assertNotIn("state.bytes", html)
        self.assertIn("$('#file').value=''", html)
        self.assertIn("parseGeneration:0", html)
        self.assertIn("parseController:null", html)
        self.assertIn("const generation=++state.parseGeneration", html)
        self.assertIn("state.parseController.abort()", html)
        self.assertIn("function currentIntent(intent)", html)
        self.assertIn("signal:intent.controller.signal", html)
        self.assertIn("if(!currentIntent(intent))return", html)
        self.assertIn("$('#run').disabled=state.running||!d.conversations.length", html)
        self.assertLess(
            html.rindex("if(!currentIntent(intent))return"),
            html.index("state.parseToken=d.parse_token"),
        )
        sample = html.split("$('#sample').onclick=async()=>", 1)[1].split(
            "async function parseBytes", 1
        )[0]
        self.assertLess(sample.index("beginParseIntent()"), sample.index("api('/api/sample'"))
        self.assertIn("if(!currentIntent(intent))return", sample)
        file_change = html.split("$('#file').onchange=async", 1)[1].split(
            "const drop=", 1
        )[0]
        self.assertLess(
            file_change.index("beginParseIntent()"),
            file_change.index("file.arrayBuffer()"),
        )
        self.assertIn("if(!currentIntent(intent))return", file_change)
        self.assertIn("d.config_error", html)

    def test_parse_rejects_body_over_upload_limit(self):
        with patch("handoff.server.MAX_UPLOAD_BYTES", 3):
            status, error = self.server.json("/api/parse", method="POST", raw=b"four")
        self.assertEqual(status, 413)
        self.assertIn("too large", error["error"])


if __name__ == "__main__":
    unittest.main()
