"""Deterministic end-to-end tests; runnable directly or through pytest."""
from __future__ import annotations

import io
import json
import math
import os
import socket
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

if __package__ in (None, ""):
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from unittest.mock import patch

from handoff.config import (
    EXTRACT_BUDGET_TOKENS,
    MAX_EXTRACT_BUDGET_TOKENS,
    STAGE_PREFS,
)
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


class InvalidOnceExtractLLM(DeterministicLLM):
    def __init__(self):
        self.extract_calls = 0

    def generate(self, model, prompt, *, json_mode=False, hint=""):
        if hint == "stage:extract":
            self.extract_calls += 1
            if self.extract_calls == 1:
                return "not json"
        return super().generate(model, prompt, json_mode=json_mode, hint=hint)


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


class StaticSynthLLM(DeterministicLLM):
    def __init__(self, reply):
        self.reply = reply

    def generate(self, model, prompt, *, json_mode=False, hint=""):
        if hint == "stage:synthesize":
            return self.reply
        return super().generate(model, prompt, json_mode=json_mode, hint=hint)


class UntrustedSynthLLM(DeterministicLLM):
    def __init__(self):
        self.synth_prompt = ""

    def generate(self, model, prompt, *, json_mode=False, hint=""):
        if hint == "stage:synthesize":
            self.synth_prompt = prompt
            return """## The user
The Acme dashboard team.
## Goal
- Move the dashboard in phase 2.
- Ship the marketing migration.
## Decisions made
- Dashboard migration is deferred to phase 2.
- Use the App Router.
- Deploy Next.js alongside CRA behind a reverse proxy.
## Constraints & preferences
- Keep staging green.
- The dashboard should come in phase 2.
- Migrate the custom design system to Tailwind.
## Open threads
- Caching remains open.
- Decide whether to migrate the design system to Tailwind."""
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

    def test_malformed_extract_retries_once_before_fallback(self):
        llm = InvalidOnceExtractLLM()
        capsule = self.pipeline(llm).run(FIXTURE_TEXT)
        self.assertFalse(capsule.degraded)
        self.assertEqual(llm.extract_calls, 4)
        self.assertFalse(any("extract chunk" in warning for warning in capsule.warnings))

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

    def test_synthetic_over_72k_input_respects_64k_and_72k_caps_quickly(self):
        conv = Conversation(
            "large",
            "Synthetic >72K",
            "pasted",
            [Turn("user", "migration constraint decision evidence " * 8500)],
        )
        self.assertGreater(conv.approx_tokens, 72000)
        selected_counts = []
        for budget in (64000, 72000):
            started = time.monotonic()
            _, stats = select([conv], DeterministicLLM(), "embed", budget=budget)
            elapsed = time.monotonic() - started
            self.assertLessEqual(stats["tokens_selected"], budget)
            self.assertGreater(stats["tokens_selected"], 0)
            self.assertLess(elapsed, 5.0)
            selected_counts.append(stats["tokens_selected"])
        self.assertGreaterEqual(selected_counts[1], selected_counts[0])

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

    def test_cli_budget_default_and_maximum(self):
        from handoff.cli import _parser

        parsed = _parser().parse_args(["capsule", "--fixture", "--no-llm"])
        self.assertEqual(parsed.budget, 64000)
        self.assertEqual(EXTRACT_BUDGET_TOKENS, 64000)
        self.assertEqual(MAX_EXTRACT_BUDGET_TOKENS, 72000)
        accepted = _parser().parse_args(
            ["capsule", "--fixture", "--no-llm", "--budget", "72000"]
        )
        self.assertEqual(accepted.budget, 72000)
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                _parser().parse_args(
                    ["capsule", "--fixture", "--no-llm", "--budget", "72001"]
                )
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

    def test_cli_hostile_ollama_url_fails_before_probe_or_runner(self):
        hostile = {"HANDOFF_OLLAMA_URL": "http://evil.example:11434"}
        with patch.dict(os.environ, hostile), patch(
            "handoff.cli.probe_models"
        ) as probe, patch("handoff.cli.ModelRunner") as runner:
            for argv in (["models"], ["capsule", "--fixture"]):
                with self.subTest(argv=argv):
                    stderr = io.StringIO()
                    with redirect_stderr(stderr):
                        status = main(argv)
                    self.assertEqual(status, 1)
                    self.assertIn("127.0.0.1", stderr.getvalue())
            probe.assert_not_called()
            runner.assert_not_called()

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

    def test_user_authority_blocks_invented_identity_and_scope_conflicts(self):
        conv = Conversation(
            "authority",
            "Authority",
            "pasted",
            [
                Turn(
                    "user",
                    "Migrate the marketing site from CRA to Next.js. Timeline is end of Q3.",
                ),
                Turn("assistant", "I recommend moving the dashboard in phase 2."),
                Turn("user", "Use the App Router."),
                Turn("assistant", "Deploy both apps behind a reverse proxy."),
                Turn(
                    "user",
                    "Document what is explicitly out of scope: dashboard migration, authentication redesign, and a full design-system rewrite.",
                ),
            ],
        )
        llm = UntrustedSynthLLM()
        sections = synthesize(llm, "model", [], conv, {})
        self.assertEqual(sections["the_user"], "Not specified.")
        self.assertNotIn("dashboard", sections["goal"].lower())
        self.assertNotIn("dashboard", sections["decisions"].lower())
        self.assertIn("App Router", sections["decisions"])
        self.assertNotIn("reverse proxy", sections["decisions"].lower())
        self.assertNotIn("dashboard should come", sections["constraints_preferences"].lower())
        self.assertNotIn("migrate the custom design", sections["constraints_preferences"].lower())
        self.assertNotIn("migrate the design system", sections["open_threads"].lower())
        self.assertIn("out of scope", sections["constraints_preferences"].lower())
        self.assertIn("end of Q3", sections["goal"])
        self.assertIn("later explicit user statements override", llm.synth_prompt)
        self.assertIn("Timeline is end of Q3", llm.synth_prompt)

    def test_extract_prompt_encodes_speaker_authority(self):
        from handoff.extract import PROMPT_HEADER

        self.assertIn("assistant question, suggestion, recommendation", PROMPT_HEADER)
        self.assertIn("Later user statements override", PROMPT_HEADER)
        self.assertIn("Do not infer", PROMPT_HEADER)

    def test_decision_authority_rejects_questions_negation_and_rejected_choices(self):
        reply = """## The user
Invented.
## Goal
- Ship.
## Decisions made
- Use the App Router.
- Use Tailwind.
## Constraints & preferences
- None.
## Open threads
- None."""
        probes = (
            ("Do not use the App Router.", "App Router"),
            ("We should not use the App Router.", "App Router"),
            ("We prefer not to use the App Router.", "App Router"),
            ("Should we use the App Router?", "App Router"),
            ("Should we use Tailwind?", "Tailwind"),
        )
        for user_text, forbidden in probes:
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                sections = synthesize(StaticSynthLLM(reply), "model", [], conv, {})
                self.assertNotIn(forbidden, sections["decisions"])

    def test_decision_matching_is_subject_specific_and_settled_only(self):
        reply = """## The user
x
## Goal
x
## Decisions made
- Use the App Router.
## Constraints & preferences
x
## Open threads
x"""
        rejected = (
            "Use the Pages Router.",
            "We want the App Router.",
            "We prefer the App Router.",
            "We should use the App Router.",
            "We will evaluate the App Router.",
            "We will discuss the App Router.",
            "We will consider the App Router.",
            "We will review the App Router.",
            "We will explore the App Router.",
            "We will test the App Router.",
            "We will revisit the App Router.",
        )
        for user_text in rejected:
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                self.assertNotIn(
                    "App Router", synthesize(StaticSynthLLM(reply), "m", [], conv, {})["decisions"]
                )
        for user_text in (
            "Use the App Router.",
            "We approved the App Router.",
            "We decided on the App Router.",
            "We will use the App Router.",
            "We must use the App Router.",
            "We chose the App Router.",
            "We adopted the App Router.",
            "We retained the App Router.",
        ):
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                self.assertIn(
                    "App Router", synthesize(StaticSynthLLM(reply), "m", [], conv, {})["decisions"]
                )

    def test_decision_requires_full_subject_support_not_shared_generic_noun(self):
        reply = """## The user
x
## Goal
x
## Decisions made
- Use server actions.
## Constraints & preferences
x
## Open threads
x"""
        conv = Conversation(
            "x", "x", "pasted", [Turn("user", "We will use server rendering.")]
        )
        decisions = synthesize(StaticSynthLLM(reply), "m", [], conv, {})["decisions"]
        self.assertNotIn("server actions", decisions.lower())

        migration_reply = reply.replace("Use server actions", "Migrate the dashboard")
        conv = Conversation(
            "x", "x", "pasted", [Turn("user", "We approved migrating the dashboard.")]
        )
        decisions = synthesize(StaticSynthLLM(migration_reply), "m", [], conv, {})["decisions"]
        self.assertIn("Migrate the dashboard", decisions)

    def test_decision_authority_uses_latest_matching_user_polarity(self):
        positive_reply = """## The user
x
## Goal
x
## Decisions made
- Use the App Router.
## Constraints & preferences
x
## Open threads
x"""
        negative_reply = positive_reply.replace("- Use the App Router.", "- Do not use the App Router.")
        rejected = Conversation(
            "x", "x", "pasted",
            [Turn("user", "Use the App Router."), Turn("user", "Do not use the App Router.")],
        )
        approved = Conversation(
            "x", "x", "pasted",
            [Turn("user", "Do not use the App Router."), Turn("user", "We approved the App Router.")],
        )
        self.assertNotIn(
            "Use the App Router", synthesize(StaticSynthLLM(positive_reply), "m", [], rejected, {})["decisions"]
        )
        self.assertIn(
            "Do not use the App Router", synthesize(StaticSynthLLM(negative_reply), "m", [], rejected, {})["decisions"]
        )
        self.assertIn(
            "Use the App Router", synthesize(StaticSynthLLM(positive_reply), "m", [], approved, {})["decisions"]
        )

    def test_mixed_rest_and_server_actions_omits_unsettled_should_language(self):
        reply = """## The user
x
## Goal
x
## Decisions made
- Keep the existing REST API backend; do not move to server actions.
- Use server actions for the marketing pages.
## Constraints & preferences
x
## Open threads
x"""
        conv = Conversation(
            "x", "x", "pasted",
            [
                Turn(
                    "user",
                    "Let's keep the REST API for now. But we should use server actions for the marketing pages.",
                )
            ],
        )
        decisions = synthesize(StaticSynthLLM(reply), "m", [], conv, {})["decisions"]
        self.assertNotIn("do not move to server actions", decisions.lower())
        self.assertNotIn("server actions", decisions.lower())

    def test_identity_requires_a_clear_introduction(self):
        reply = """## The user
Invented team.
## Goal
x
## Decisions made
x
## Constraints & preferences
x
## Open threads
x"""
        absent = (
            "I'm working from home today.",
            "I am migrating the app from CRA to Next.js.",
            "Our team is using Next.js for this migration.",
        )
        for user_text in absent:
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                self.assertEqual(
                    synthesize(StaticSynthLLM(reply), "m", [], conv, {})["the_user"],
                    "Not specified.",
                )
        explicit = (
            ("My name is Parth Singh.", "My name is Parth Singh."),
            ("I'm Parth, the product lead.", "I'm Parth, the product lead."),
            ("I'm Jane, CTO at Acme.", "I'm Jane, CTO at Acme."),
            ("I'm the product lead.", "I'm the product lead."),
        )
        for user_text, expected in explicit:
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                self.assertEqual(
                    synthesize(StaticSynthLLM(reply), "m", [], conv, {})["the_user"],
                    expected,
                )

    def test_identity_rejects_status_names_and_other_person_comma_tails(self):
        reply = """## The user
Invented.
## Goal
x
## Decisions made
x
## Constraints & preferences
x
## Open threads
x"""
        probes = (
            "I'm Home, product lead.",
            "I'm Ready, product lead.",
            "I'm Blocked, product lead.",
            "I'm Working, product lead.",
            "I'm Parth, the project owner is Sam.",
        )
        for user_text in probes:
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                self.assertEqual(
                    synthesize(StaticSynthLLM(reply), "m", [], conv, {})["the_user"],
                    "Not specified.",
                )

    def test_scope_supports_suffix_form_and_later_explicit_approval(self):
        reply = """## The user
x
## Goal
- Complete dashboard migration.
## Decisions made
- Complete dashboard migration in phase 2.
## Constraints & preferences
x
## Open threads
x"""
        excluded = Conversation(
            "x", "x", "pasted", [Turn("user", "Dashboard migration is explicitly out of scope.")]
        )
        sections = synthesize(StaticSynthLLM(reply), "m", [], excluded, {})
        self.assertNotIn("dashboard", sections["goal"].lower())
        self.assertNotIn("dashboard", sections["decisions"].lower())
        self.assertIn("Dashboard migration is explicitly out of scope.", sections["constraints_preferences"])

        approved = Conversation(
            "x", "x", "pasted",
            [
                Turn("user", "Out of scope: dashboard migration."),
                Turn("user", "We approved dashboard migration for phase 2."),
            ],
        )
        sections = synthesize(StaticSynthLLM(reply), "m", [], approved, {})
        self.assertIn("dashboard", sections["goal"].lower())
        self.assertNotIn("out of scope", sections["constraints_preferences"].lower())

    def test_scope_reversal_is_subject_specific_and_supports_in_scope_phrases(self):
        reply = """## The user
x
## Goal
- Complete dashboard migration.
## Decisions made
- Complete dashboard migration.
## Constraints & preferences
x
## Open threads
x"""
        unrelated = Conversation(
            "x", "x", "pasted",
            [
                Turn("user", "Out of scope: dashboard migration."),
                Turn("user", "We approved the marketing migration."),
            ],
        )
        sections = synthesize(StaticSynthLLM(reply), "m", [], unrelated, {})
        self.assertNotIn("dashboard", sections["goal"].lower())
        for reversal in (
            "Dashboard migration is no longer out of scope.",
            "Dashboard migration is back in scope.",
        ):
            with self.subTest(reversal=reversal):
                conv = Conversation(
                    "x", "x", "pasted",
                    [Turn("user", "Out of scope: dashboard migration."), Turn("user", reversal)],
                )
                sections = synthesize(StaticSynthLLM(reply), "m", [], conv, {})
                self.assertIn("dashboard", sections["goal"].lower())
                self.assertNotIn("out of scope", sections["constraints_preferences"].lower())

    def test_scope_declaration_must_be_affirmative_and_declarative(self):
        reply = """## The user
x
## Goal
- Complete dashboard migration.
## Decisions made
x
## Constraints & preferences
x
## Open threads
x"""
        probes = (
            "Should this be out of scope: dashboard migration?",
            "Maybe dashboard migration is out of scope.",
            "I don't think dashboard migration is out of scope.",
        )
        for user_text in probes:
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                sections = synthesize(StaticSynthLLM(reply), "m", [], conv, {})
                self.assertIn("dashboard", sections["goal"].lower())
                self.assertNotIn("out of scope", sections["constraints_preferences"].lower())

    def test_scope_reopens_for_explicit_dashboard_migration_decisions(self):
        reply = """## The user
x
## Goal
- Complete dashboard migration.
## Decisions made
- Migrate the dashboard.
## Constraints & preferences
x
## Open threads
x"""
        for approval in (
            "We will migrate the dashboard.",
            "We approved migrating the dashboard.",
            "We decided to migrate the dashboard.",
        ):
            with self.subTest(approval=approval):
                conv = Conversation(
                    "x", "x", "pasted",
                    [Turn("user", "Out of scope: dashboard migration."), Turn("user", approval)],
                )
                sections = synthesize(StaticSynthLLM(reply), "m", [], conv, {})
                self.assertIn("dashboard", sections["goal"].lower())
                self.assertIn("Migrate the dashboard", sections["decisions"])
                self.assertNotIn("out of scope", sections["constraints_preferences"].lower())

    def test_deadlines_require_declarative_nonnegated_forms(self):
        reply = """## The user
x
## Goal
- Ship by Friday.
## Decisions made
x
## Constraints & preferences
x
## Open threads
x"""
        rejected = (
            "Can we ship by Friday?",
            "Do not ship by Friday.",
            "Maybe ship by Friday.",
        )
        for user_text in rejected:
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                self.assertNotIn(
                    "Friday", synthesize(StaticSynthLLM(reply), "m", [], conv, {})["goal"]
                )
        for user_text in ("The launch is due Friday.", "Ship by Q3."):
            with self.subTest(user_text=user_text):
                conv = Conversation("x", "x", "pasted", [Turn("user", user_text)])
                goal = synthesize(StaticSynthLLM(reply), "m", [], conv, {})["goal"]
                expected = "Friday" if "Friday" in user_text else "Q3"
                self.assertIn(expected, goal)

    def test_deadline_chronology_keeps_only_latest_explicit_timeline(self):
        reply = """## The user
x
## Goal
- Timeline is Q3.
- Timeline is Q4.
## Decisions made
x
## Constraints & preferences
x
## Open threads
x"""
        conv = Conversation(
            "x", "x", "pasted",
            [Turn("user", "Timeline is Q3."), Turn("user", "Timeline is Q4.")],
        )
        goal = synthesize(StaticSynthLLM(reply), "m", [], conv, {})["goal"]
        self.assertNotIn("Q3", goal)
        self.assertIn("Q4", goal)
        for replacement in (
            "Timeline is no longer Q3; use Q4 instead.",
            "Timeline is no longer Q3. Use Q4 instead.",
        ):
            with self.subTest(replacement=replacement):
                conv = Conversation(
                    "x", "x", "pasted",
                    [Turn("user", "Timeline is Q3."), Turn("user", replacement)],
                )
                goal = synthesize(StaticSynthLLM(reply), "m", [], conv, {})["goal"]
                self.assertNotIn("Q3", goal)
                self.assertIn("Q4", goal)

    def test_protected_authority_survives_global_cap(self):
        reply = """## The user
invented
## Goal
%s
## Decisions made
- invented
## Constraints & preferences
- invented
## Open threads
- invented""" % ("x" * 5000)
        conv = Conversation(
            "x", "x", "pasted",
            [
                Turn("user", "I'm Parth, the product lead."),
                Turn("user", "Timeline is end of Q3."),
                Turn("user", "Dashboard migration is explicitly out of scope."),
            ],
        )
        with patch("handoff.synthesize.SYNTH_OUT_MAX_CHARS", 3200):
            sections = synthesize(StaticSynthLLM(reply), "m", [], conv, {})
        self.assertLessEqual(sum(map(len, sections.values())), 3200)
        self.assertIn("I'm Parth, the product lead.", sections["the_user"])
        self.assertIn("end of Q3", sections["goal"])
        self.assertIn("Dashboard migration is explicitly out of scope.", sections["constraints_preferences"])

    def test_many_long_scope_items_obey_absolute_cap_with_markers(self):
        reply = """## The user
x
## Goal
x
## Decisions made
x
## Constraints & preferences
x
## Open threads
x"""
        for count in (10, 60):
            turns = [
                Turn("user", f"Out of scope: item-{index} " + "detail " * 60 + ".")
                for index in range(count)
            ]
            conv = Conversation("x", "x", "pasted", turns)
            with self.subTest(count=count), patch(
                "handoff.synthesize.SYNTH_OUT_MAX_CHARS", 3200
            ):
                sections = synthesize(StaticSynthLLM(reply), "m", [], conv, {})
                self.assertLessEqual(sum(map(len, sections.values())), 3200)
                self.assertIn("protected item", sections["constraints_preferences"])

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
