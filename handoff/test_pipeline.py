"""Deterministic end-to-end tests; runnable directly or through pytest."""
from __future__ import annotations

import io
import json
import math
import os
import socket
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

if __package__ in (None, ""):
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from unittest.mock import patch

from handoff.config import STAGE_PREFS
from handoff.capsule import coherent_tail
from handoff.cli import main
from handoff.deterministic import DeterministicLLM
from handoff.engine import EngineError
from handoff.extract import ExtractError, extract_chunk
from handoff.models import Chunk, Conversation, Finding, Turn
from handoff.pipeline import Pipeline
from handoff.select import chunk, salience, select
from handoff.sources import parse_conversations
from handoff.sources.fixture import FIXTURE_TEXT
from handoff.synthesize import synthesize
from handoff.test_engine import FakeOllama


class BrokenExtractLLM(DeterministicLLM):
    mode = "raise"

    def generate(self, model, prompt, *, json_mode=False, hint=""):
        if hint == "stage:extract":
            if self.mode == "raise":
                raise RuntimeError("extract broke")
            return "not json"
        return super().generate(model, prompt, json_mode=json_mode, hint=hint)


class InvalidExtractLLM(BrokenExtractLLM):
    mode = "invalid"


class CapturingLLM(DeterministicLLM):
    def __init__(self):
        self.hints = []

    def generate(self, model, prompt, *, json_mode=False, hint=""):
        self.hints.append(hint)
        return super().generate(model, prompt, json_mode=json_mode, hint=hint)


class HugeSynthLLM(DeterministicLLM):
    def generate(self, model, prompt, *, json_mode=False, hint=""):
        if hint == "stage:synthesize":
            return "\n".join(
                f"## {heading}\n{'x' * 200}"
                for heading in (
                    "The user", "Goal", "Decisions made",
                    "Constraints & preferences", "Open threads",
                )
            )
        return super().generate(model, prompt, json_mode=json_mode, hint=hint)


class CascadingLLM(DeterministicLLM):
    def __init__(self, fail_stage):
        self.fail_stage = fail_stage

    def embed(self, model, texts):
        if self.fail_stage == "select":
            raise EngineError("boom", kind="missing", stage="select", model=model)
        return super().embed(model, texts)

    def generate(self, model, prompt, *, json_mode=False, hint=""):
        stage = hint.removeprefix("stage:")
        if self.fail_stage == stage:
            raise EngineError("boom", kind="missing", stage=stage, model=model)
        return super().generate(model, prompt, json_mode=json_mode, hint=hint)


class PipelineTests(unittest.TestCase):
    def pipeline(self, llm=None, target="generic", budget=12000):
        return Pipeline(llm or DeterministicLLM(), STAGE_PREFS, budget, target)

    def test_fixture_all_targets(self):
        headings = (
            "## What this is",
            "## The user",
            "## Goal",
            "## Decisions made",
            "## Constraints & preferences",
            "## Open threads",
            "## Where we left off",
        )
        for target in ("chatgpt", "claude", "gemini", "generic"):
            with self.subTest(target=target):
                capsule = self.pipeline(target=target).run(FIXTURE_TEXT)
                for heading in headings:
                    self.assertIn(heading, capsule.markdown)
                self.assertGreater(capsule.savings_pct, 50)
                self.assertFalse(capsule.degraded)
                self.assertTrue(capsule.model_chain)

    def test_raising_extract_degrades_but_returns(self):
        capsule = self.pipeline(BrokenExtractLLM()).run(FIXTURE_TEXT)
        self.assertTrue(capsule.degraded)
        self.assertTrue(any("extract" in warning for warning in capsule.warnings))
        self.assertIn("## Goal", capsule.markdown)

    def test_invalid_extract_degrades_but_returns(self):
        capsule = self.pipeline(InvalidExtractLLM()).run(FIXTURE_TEXT)
        self.assertTrue(capsule.degraded)
        self.assertTrue(any("extract" in warning for warning in capsule.warnings))

    def test_engine_errors_cascade_per_stage_and_emit_warn_events(self):
        expected = {
            "select": "stage select fell back to deterministic selection (engine: missing)",
            "extract": "stage extract fell back to deterministic extraction (engine: missing)",
            "synthesize": "stage synthesize fell back to deterministic synthesis (engine: missing)",
        }
        for stage, warning in expected.items():
            with self.subTest(stage=stage):
                events = []
                capsule = Pipeline(
                    CascadingLLM(stage), STAGE_PREFS, 12000, "generic", events.append
                ).run(FIXTURE_TEXT)
                self.assertTrue(capsule.degraded)
                self.assertIn(warning, capsule.warnings)
                self.assertTrue(
                    any(event.kind == "warn" and event.msg == warning for event in events)
                )

    def test_garbage_is_user_error(self):
        with self.assertRaises(ValueError):
            self.pipeline().run(b"\x00" * 100)

    def test_budget_respected(self):
        convs = parse_conversations(FIXTURE_TEXT)
        _, stats = select(convs, DeterministicLLM(), "embed", budget=4000)
        self.assertLessEqual(stats["tokens_selected"], 4000)

    def test_zero_negative_and_tiny_budgets_are_hard_caps(self):
        convs = parse_conversations(FIXTURE_TEXT)
        for budget in (-10, 0, 1, 100):
            with self.subTest(budget=budget):
                _, stats = select(convs, DeterministicLLM(), "embed", budget=budget)
                self.assertLessEqual(stats["tokens_selected"], max(0, budget))

    def test_event_callback_failure_never_escapes(self):
        def broken_event(_event):
            raise RuntimeError("UI disconnected")

        capsule = Pipeline(
            DeterministicLLM(), STAGE_PREFS, 12000, "generic", broken_event
        ).run(FIXTURE_TEXT)
        self.assertIn("## Goal", capsule.markdown)
        self.assertTrue(any("callback" in item for item in capsule.warnings))
        self.assertTrue(capsule.degraded)

    def test_done_event_failure_is_returned_as_degraded_warning(self):
        def fail_at_done(event):
            if event.stage == "done":
                raise RuntimeError("done listener broke")

        capsule = Pipeline(
            DeterministicLLM(), STAGE_PREFS, 12000, "generic", fail_at_done
        ).run(FIXTURE_TEXT)
        self.assertTrue(capsule.degraded)
        self.assertTrue(any("done listener broke" in item for item in capsule.warnings))

    def test_oversized_slices_keep_role_prefix_and_size(self):
        conv = Conversation("x", "huge", "pasted", [Turn("user", "z" * 200)])
        chunks = chunk([conv], chunk_tokens=10)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(item.text.startswith("USER: ") for item in chunks))
        self.assertTrue(all(item.approx_tokens <= 10 for item in chunks))

    def test_minimum_chunk_size_covers_every_role_prefix(self):
        for role in ("user", "assistant", "system"):
            with self.subTest(role=role):
                pieces = chunk(
                    [Conversation("x", role, "pasted", [Turn(role, "z" * 100)])],
                    chunk_tokens=3,
                )
                self.assertTrue(all(item.text.startswith(f"{role.upper()}: ") for item in pieces))
                self.assertTrue(all(item.approx_tokens <= 3 for item in pieces))
        with self.assertRaisesRegex(ValueError, "at least 3"):
            chunk([Conversation("x", "tiny", "pasted", [])], chunk_tokens=2)

    def test_joined_tiny_turns_never_cross_chunk_boundary(self):
        roles = ("user", "assistant", "system")
        conv = Conversation(
            "joined",
            "tiny turns",
            "pasted",
            [Turn(roles[index % len(roles)], "x") for index in range(1000)],
        )
        for target in (3, 10, 1200):
            with self.subTest(target=target):
                pieces = chunk([conv], chunk_tokens=target)
                self.assertTrue(pieces)
                self.assertTrue(
                    all(item.approx_tokens == len(item.text) // 3.6 for item in pieces)
                )
                self.assertTrue(all(item.approx_tokens <= target for item in pieces))
                self.assertTrue(
                    all(
                        block.startswith(("USER: ", "ASSISTANT: ", "SYSTEM: "))
                        for item in pieces
                        for block in item.text.split("\n\n")
                    )
                )

    def test_tiny_budget_surfaces_mandatory_omission(self):
        capsule = self.pipeline(budget=0).run(FIXTURE_TEXT)
        self.assertTrue(capsule.degraded)
        self.assertTrue(
            any("mandatory" in warning and "hard token cap" in warning
                for warning in capsule.warnings)
        )

    def test_cli_rejects_negative_budget_with_usage_exit(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                main(["capsule", "--fixture", "--no-llm", "--budget", "-1"])
        self.assertEqual(raised.exception.code, 2)

    def test_cli_default_uses_model_runner_with_fake_ollama(self):
        behaviors = {model: "happy" for chain in STAGE_PREFS.values() for model in chain}
        with FakeOllama(behaviors) as fake, patch.dict(
            os.environ, {"HANDOFF_OLLAMA_URL": fake.base_url}
        ), patch("handoff.engine.free_ram_gb", return_value=math.inf):
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                status = main(["capsule", "--fixture"])
        self.assertEqual(status, 0)
        self.assertIn("# Context capsule", stdout.getvalue())
        self.assertNotIn("degraded —", stderr.getvalue())
        self.assertNotIn("isn't running", stderr.getvalue())

    def test_cli_default_down_degrades_and_json_includes_warning(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        closed_url = f"http://127.0.0.1:{probe.getsockname()[1]}"
        probe.close()
        with patch.dict(os.environ, {"HANDOFF_OLLAMA_URL": closed_url}):
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                status = main(["capsule", "--fixture", "--json"])
        payload = json.loads(stdout.getvalue())
        self.assertEqual(status, 0)
        self.assertTrue(payload["degraded"])
        self.assertTrue(any("isn't running" in item for item in payload["warnings"]))
        self.assertIn("start it, or use --no-llm", stderr.getvalue())

        with patch.dict(os.environ, {"HANDOFF_OLLAMA_URL": closed_url}):
            models_stdout = io.StringIO()
            with redirect_stdout(models_stdout):
                models_status = main(["models"])
        self.assertEqual(models_status, 0)
        self.assertIn("isn't running", models_stdout.getvalue())
        self.assertIn("[UNKNOWN]", models_stdout.getvalue())
        self.assertNotIn("[MISSING]", models_stdout.getvalue())

    def test_models_resolves_live_presence_and_missing(self):
        installed = STAGE_PREFS["select"][0]
        with FakeOllama({installed: "happy"}) as fake, patch.dict(
            os.environ, {"HANDOFF_OLLAMA_URL": fake.base_url}
        ):
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                status = main(["models"])
        rendered = stdout.getvalue()
        self.assertEqual(status, 0)
        self.assertIn(f"{installed} [resolved]", rendered)
        self.assertIn("[MISSING]", rendered)

    def test_reachable_tags_failures_are_reported_truthfully(self):
        cases = (
            ("malformed", "invalid response"),
            (401, "HTTP 401"),
            (500, "HTTP 500"),
        )
        for tags_behavior, detail in cases:
            with self.subTest(tags_behavior=tags_behavior), FakeOllama(
                {STAGE_PREFS["select"][0]: "happy"},
                tags_behavior=tags_behavior,
            ) as fake, patch.dict(
                os.environ, {"HANDOFF_OLLAMA_URL": fake.base_url}
            ):
                stdout, stderr = io.StringIO(), io.StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    status = main(["capsule", "--fixture", "--json"])
                payload = json.loads(stdout.getvalue())
                self.assertEqual(status, 0)
                self.assertTrue(payload["degraded"])
                self.assertIn("Ollama is reachable", stderr.getvalue())
                self.assertIn(detail, stderr.getvalue())
                self.assertNotIn("isn't running", stderr.getvalue())
                self.assertTrue(
                    any(detail in warning for warning in payload["warnings"])
                )

                models_stdout = io.StringIO()
                with redirect_stdout(models_stdout):
                    models_status = main(["models"])
                models_text = models_stdout.getvalue()
                self.assertEqual(models_status, 0)
                self.assertIn("Ollama is reachable", models_text)
                self.assertIn(detail, models_text)
                self.assertIn("[UNKNOWN]", models_text)
                self.assertNotIn("isn't running", models_text)

    def test_question_bonus_only_counts_user_question(self):
        assistant_question = Chunk(0, "x", "USER: statement\n\nASSISTANT: why?", 10, 0, 2)
        user_question = Chunk(1, "x", "USER: why?\n\nASSISTANT: statement", 10, 0, 2)
        embed = lambda _texts: [[1.0]]
        self.assertAlmostEqual(
            salience(user_question, [[1.0]], embed)
            - salience(assistant_question, [[1.0]], embed),
            0.15,
        )

    def test_strict_extract_schema_degrades(self):
        class MissingConfidence(DeterministicLLM):
            def generate(self, model, prompt, *, json_mode=False, hint=""):
                return '[{"kind":"goal","text":"ship"}]'

        item = Chunk(0, "x", "USER: ship", 2, 0, 1)
        with self.assertRaises(ExtractError):
            extract_chunk(MissingConfidence(), "model", item)
        capsule = self.pipeline(MissingConfidence()).run(FIXTURE_TEXT)
        self.assertTrue(capsule.degraded)
        self.assertTrue(any("extract" in warning for warning in capsule.warnings))

    def test_global_synth_cap_preserves_every_section(self):
        conv = Conversation("x", "cap", "pasted", [Turn("user", "hello")])
        with patch("handoff.synthesize.SYNTH_OUT_MAX_CHARS", 100):
            sections = synthesize(HugeSynthLLM(), "model", [], conv, {})
        self.assertEqual(
            set(sections),
            {"the_user", "goal", "decisions", "constraints_preferences", "open_threads"},
        )
        self.assertTrue(all(value for value in sections.values()))
        self.assertLessEqual(sum(map(len, sections.values())), 100)

    def test_source_adapter_warnings_propagate(self):
        data = (
            '[{"uuid":"c1","name":"warn","chat_messages":['
            '{"sender":"unknown","text":"skip"},'
            '{"sender":"human","text":"keep"}]}]'
        )
        capsule = self.pipeline().run(data)
        self.assertTrue(any("unknown sender" in warning for warning in capsule.warnings))

    def test_coherent_tail_and_unmatched_behavior(self):
        turns = [
            Turn("user", "u1"), Turn("assistant", "a1"),
            Turn("user", "u2"), Turn("assistant", "a2"),
        ]
        self.assertEqual([turn.text for turn in coherent_tail(turns)], ["u2", "a2"])
        self.assertEqual(
            [turn.text for turn in coherent_tail(turns + [Turn("user", "u3")])],
            ["u3"],
        )
        self.assertEqual(
            [turn.text for turn in coherent_tail([Turn("assistant", "solo")])],
            ["solo"],
        )

    def test_stage_hints_and_truthful_deterministic_chain(self):
        llm = CapturingLLM()
        capsule = self.pipeline(llm).run(FIXTURE_TEXT)
        self.assertTrue(all(hint.startswith("stage:") for hint in llm.hints))
        self.assertIn("stage:extract", llm.hints)
        self.assertIn("stage:synthesize", llm.hints)
        self.assertEqual(
            capsule.model_chain,
            ["select=deterministic", "extract=deterministic", "synthesize=deterministic"],
        )

    def test_byte_stability(self):
        first = self.pipeline().run(FIXTURE_TEXT).markdown
        second = self.pipeline().run(FIXTURE_TEXT).markdown
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
