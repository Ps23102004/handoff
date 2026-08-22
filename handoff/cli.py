"""Command-line interface for the deterministic milestone."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from handoff.capsule import savings_badge
from handoff.config import EXTRACT_BUDGET_TOKENS, FAST_PREFS, RATES, STAGE_PREFS, TARGETS
from handoff.deterministic import DeterministicLLM
from handoff.pipeline import Pipeline
from handoff.sources.fixture import FIXTURE_TEXT


def _nonnegative_budget(value: str) -> int:
    try:
        budget = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("budget must be an integer") from exc
    if budget < 0:
        raise argparse.ArgumentTypeError("budget must be zero or greater")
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
        "--budget", type=_nonnegative_budget, default=EXTRACT_BUDGET_TOKENS
    )
    capsule.add_argument("--model", action="append", default=[], metavar="STAGE=NAME")
    capsule.add_argument("--json", action="store_true")
    capsule.add_argument("-o", "--output")
    sub.add_parser("models", help="show the configured model chains")
    sub.add_parser("serve", help="start the local UI (future milestone)")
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


def _capsule(args) -> int:
    if not args.no_llm:
        print(
            "engine wiring pending (milestone 3) — running deterministic",
            file=sys.stderr,
        )
    capsule = Pipeline(
        DeterministicLLM(),
        _prefs(args),
        budget=args.budget,
        target=args.target,
        on_event=_event,
    ).run(_input(args))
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
    for stage, chain in STAGE_PREFS.items():
        entries = []
        for model in chain:
            rate = RATES.get(model)
            detail = (
                f"{rate[0]:g} prefill/{rate[1]:g} gen tok/s, {rate[2]:g} GB"
                if rate
                else "rate unknown"
            )
            entries.append(f"{model} ({detail})")
        print(f"{stage}: {' -> '.join(entries)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        if args.command == "capsule":
            return _capsule(args)
        if args.command == "models":
            return _models()
        print("serve lands in milestone 4")
        return 0
    except ValueError as exc:
        print(f"handoff: {exc}", file=sys.stderr)
        return 2 if "unrecognized input" in str(exc) else 1
    except Exception as exc:
        print(f"handoff: unexpected error: {exc}", file=sys.stderr)
        return 1
