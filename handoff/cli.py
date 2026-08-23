"""Command-line interface for the deterministic milestone."""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from handoff.capsule import savings_badge
import handoff.config as config
from handoff.config import (
    EXTRACT_BUDGET_TOKENS,
    FAST_PREFS,
    MAX_EXTRACT_BUDGET_TOKENS,
    RATES,
    STAGE_PREFS,
    TARGETS,
)
from handoff.deterministic import DeterministicLLM
from handoff.engine import ModelProbeError, ModelRunner, probe_models
from handoff.pipeline import Pipeline
from handoff.sources.fixture import FIXTURE_TEXT


def _nonnegative_budget(value: str) -> int:
    try:
        budget = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("budget must be an integer") from exc
    if budget < 0:
        raise argparse.ArgumentTypeError("budget must be zero or greater")
    if budget > MAX_EXTRACT_BUDGET_TOKENS:
        raise argparse.ArgumentTypeError(
            f"budget must be {MAX_EXTRACT_BUDGET_TOKENS:,} or less"
        )
    return budget


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="handoff")
    sub = parser.add_subparsers(dest="command", required=True)
    capsule = sub.add_parser("capsule", help="build a portable context capsule")
    capsule.add_argument("INPUT", nargs="?", default="-")
    capsule.add_argument("--fixture", action="store_true")
    capsule.add_argument("--no-llm", action="store_true")
    capsule.add_argument("--fast", action="store_true")
    capsule.add_argument("--target", choices=TARGETS, default="generic")
    capsule.add_argument(
        "--budget",
        type=_nonnegative_budget,
        default=EXTRACT_BUDGET_TOKENS,
        help=(
            f"hard extraction cap in approx tokens (default: {EXTRACT_BUDGET_TOKENS}; "
            f"max: {MAX_EXTRACT_BUDGET_TOKENS})"
        ),
    )
    capsule.add_argument("--model", action="append", default=[], metavar="STAGE=NAME")
    capsule.add_argument("--json", action="store_true")
    capsule.add_argument("-o", "--output")
    sub.add_parser("models", help="show the configured model chains")
    doctor = sub.add_parser("doctor", help="run system health checks and diagnostics")
    doctor.add_argument("--json", action="store_true", help="emit diagnostic report as JSON")
    serve = sub.add_parser("serve", help="start the local browser UI")
    serve.add_argument("--port", type=int, default=config.PORT)
    return parser


def _prefs(args) -> dict[str, list[str]]:
    base = FAST_PREFS if args.fast else STAGE_PREFS
    prefs = {stage: list(chain) for stage, chain in base.items()}
    for override in args.model:
        if "=" not in override:
            raise ValueError(f"invalid --model {override!r}; expected STAGE=NAME")
        stage, model = override.split("=", 1)
        if stage not in prefs or not model.strip():
            raise ValueError(f"invalid --model {override!r}")
        prefs[stage] = [model.strip()]
    return prefs


def _input(args) -> bytes | str:
    if args.fixture:
        return FIXTURE_TEXT
    if args.INPUT == "-":
        return sys.stdin.buffer.read()
    return Path(args.INPUT).read_bytes()


def _event(event) -> None:
    print(f"[{event.stage}] {event.msg}", file=sys.stderr)


def _base_url() -> str:
    return config.ollama_base_url(
        os.environ.get("HANDOFF_OLLAMA_URL", config.OLLAMA_URL)
    )


def _ollama_guidance(base_url: str) -> str:
    address = base_url.removeprefix("http://").removeprefix("https://")
    return f"Ollama isn't running on {address} — start it, or use --no-llm"


def _probe_failure_message(
    base_url: str, error: ModelProbeError, *, fallback: bool = True
) -> str:
    if error.kind == "unreachable":
        return _ollama_guidance(base_url)
    address = base_url.removeprefix("http://").removeprefix("https://")
    if error.kind == "http":
        detail = f"/api/tags returned HTTP {error.status}"
    else:
        detail = f"/api/tags returned an invalid response: {error}"
    outcome = "using deterministic fallback" if fallback else "model availability is unknown"
    return f"Ollama is reachable on {address}, but {detail} — {outcome}"


def _capsule(args) -> int:
    prefs = _prefs(args)
    preflight_warning: str | None = None
    if args.no_llm:
        llm = DeterministicLLM()
    else:
        base_url = _base_url()
        try:
            probe_models(base_url, timeout=2)
            llm = ModelRunner(prefs, on_event=_event, base_url=base_url)
        except ModelProbeError as exc:
            guidance = _probe_failure_message(base_url, exc)
            print(guidance, file=sys.stderr)
            preflight_warning = guidance
            llm = DeterministicLLM()
    capsule = Pipeline(
        llm,
        prefs,
        budget=args.budget,
        target=args.target,
        on_event=_event,
    ).run(_input(args))
    if preflight_warning:
        capsule.warnings.append(preflight_warning)
        capsule.degraded = True
    rendered = json.dumps(asdict(capsule), ensure_ascii=False, indent=2) if args.json else capsule.markdown
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    badge = savings_badge(capsule)
    if not args.json:
        print(f"\n{badge}")
    if capsule.degraded:
        print(f"degraded — {len(capsule.warnings)} warning(s); {badge}", file=sys.stderr)
    return 0


def _models() -> int:
    base_url = _base_url()
    probe_error: ModelProbeError | None = None
    try:
        present = probe_models(base_url, timeout=2)
    except ModelProbeError as exc:
        probe_error = exc
        print(_probe_failure_message(base_url, exc, fallback=False))
        present = set()
    for stage, chain in STAGE_PREFS.items():
        entries = []
        for model in chain:
            rate = RATES.get(model)
            detail = (
                f"{rate[0]:g} prefill/{rate[1]:g} gen tok/s, {rate[2]:g} GB"
                if rate
                else "rate unknown"
            )
            if probe_error:
                status = "UNKNOWN"
            else:
                status = "resolved" if model in present else "MISSING"
            entries.append(f"{model} [{status}] ({detail})")
        print(f"{stage}: {' -> '.join(entries)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        if args.command == "capsule":
            return _capsule(args)
        if args.command == "models":
            return _models()
        if args.command == "doctor":
            from handoff.doctor import format_report, run_diagnostics

            report = run_diagnostics()
            if getattr(args, "json", False):
                print(json.dumps(report, indent=2, default=str))
            else:
                print(format_report(report))
            return 0 if report.get("ok") else 1
        if not 0 <= args.port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        from handoff.server import serve

        serve(args.port)
        return 0
    except ValueError as exc:
        print(f"handoff: {exc}", file=sys.stderr)
        return 2 if "unrecognized input" in str(exc) else 1
    except Exception as exc:
        print(f"handoff: unexpected error: {exc}", file=sys.stderr)
        return 1
