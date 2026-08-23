"""End-to-end handoff pipeline with a deterministic floor at every stage."""
from __future__ import annotations

import time

from handoff.capsule import build_capsule, coherent_tail
from handoff.config import EXTRACT_BUDGET_TOKENS
from handoff.deterministic import DeterministicLLM
from handoff.engine import EngineError
from handoff.extract import ExtractError, extract_chunk
from handoff.models import Capsule, Conversation, LLM, RunEvent, Turn
from handoff.select import select
from handoff.sources import REGISTRY, detect, parse_conversations
from handoff.synthesize import synthesize


class PipelineCancelled(RuntimeError):
    """Cooperative cancellation raised only at safe stage/chunk boundaries."""


class Pipeline:
    def __init__(
        self,
        llm: LLM,
        prefs: dict,
        budget: int = EXTRACT_BUDGET_TOKENS,
        target: str = "generic",
        on_event=None,
        should_cancel=None,
    ):
        self.llm = llm
        self.prefs = prefs
        self.budget = max(0, int(budget))
        self.target = target
        self.on_event = on_event
        self.should_cancel = should_cancel
        self._event_warnings: list[str] = []
        self._events_enabled = True

    def _emit(self, stage: str, msg: str, kind: str = "status") -> None:
        if self.on_event and self._events_enabled:
            try:
                self.on_event(RunEvent(stage=stage, msg=msg, kind=kind, at=time.time()))
            except Exception as exc:
                self._event_warnings.append(f"progress callback disabled: {exc}")
                self._events_enabled = False

    def _check_cancelled(self) -> None:
        if self.should_cancel and self.should_cancel():
            raise PipelineCancelled("run cancelled")

    def run(
        self,
        data: bytes | str,
        kind: str | None = None,
        conv_id: str | None = None,
    ) -> Capsule:
        started = time.monotonic()
        warnings: list[str] = []
        degraded = False
        self._event_warnings = []
        self._events_enabled = True
        called_stages: set[str] = set()
        fallback_stages: set[str] = set()
        requested_success: dict[str, str] = {}

        self._emit("parsing", "parsing input")
        self._check_cancelled()
        try:
            resolved_kind = kind or detect(data)
            convs = parse_conversations(data, resolved_kind)
            adapter = next(
                (item for item in REGISTRY if item.kind == resolved_kind), None
            )
            if adapter:
                warnings.extend(f"source: {warning}" for warning in adapter.warnings)
        except ValueError as exc:
            if "unrecognized input" in str(exc):
                raise
            resolved_kind = kind or "pasted"
            warnings.append(f"parse degraded: {exc}")
            degraded = True
            text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
            convs = [
                Conversation(
                    id="degraded-0",
                    title="Recovered input",
                    source=resolved_kind,
                    turns=[Turn(role="user", text=text.strip())],
                )
            ]
        except Exception as exc:
            warnings.append(f"parse degraded: {exc}")
            degraded = True
            text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
            convs = [
                Conversation(
                    id="degraded-0",
                    title="Recovered input",
                    source=kind or "pasted",
                    turns=[Turn(role="user", text=text.strip())],
                )
            ]
        if not convs:
            warnings.append("parse produced no conversations; using an empty recovery conversation")
            degraded = True
            convs = [Conversation("degraded-0", "Recovered input", resolved_kind, [])]

        conv = self._choose_conversation(convs, conv_id, warnings)
        self._check_cancelled()
        approx_tokens_in = conv.approx_tokens

        select_model = self._model("select", "deterministic-embed")
        called_stages.add("select")
        self._emit("selecting", "selecting salient chunks")
        try:
            selected, selection_stats = select(conv.turns and [conv] or [], self.llm, select_model, self.budget)
            requested_success["select"] = select_model
        except EngineError as exc:
            warning = (
                f"stage select fell back to deterministic selection "
                f"(engine: {exc.kind})"
            )
            warnings.append(warning)
            self._emit("selecting", warning, "warn")
            degraded = True
            fallback_stages.add("select")
            selected, selection_stats = select(
                conv.turns and [conv] or [], DeterministicLLM(), select_model, self.budget
            )
        except Exception as exc:
            if type(self.llm) is DeterministicLLM:
                raise
            warnings.append(f"select degraded: {exc}")
            degraded = True
            fallback_stages.add("select")
            selected, selection_stats = select(
                conv.turns and [conv] or [], DeterministicLLM(), select_model, self.budget
            )
        mandatory_omitted = int(selection_stats.get("mandatory_omitted", 0))
        if mandatory_omitted:
            warnings.append(
                f"select budget omitted {mandatory_omitted} mandatory "
                "first/last context chunk(s) to preserve the hard token cap"
            )
            degraded = True

        extract_model = self._model("extract", "deterministic-extract")
        findings = []
        total = len(selected)
        for number, item in enumerate(selected, 1):
            self._check_cancelled()
            called_stages.add("extract")
            self._emit("extracting", f"extracting {number}/{total}", "progress")
            try:
                findings.extend(extract_chunk(self.llm, extract_model, item))
                requested_success["extract"] = extract_model
            except ExtractError:
                self._emit(
                    "extracting",
                    f"chunk {item.idx} returned malformed findings; retrying once",
                    "warn",
                )
                try:
                    findings.extend(extract_chunk(self.llm, extract_model, item))
                    requested_success["extract"] = extract_model
                except EngineError as exc:
                    warning = (
                        "stage extract fell back to deterministic extraction "
                        f"(engine: {exc.kind})"
                    )
                    warnings.append(warning)
                    self._emit("extracting", warning, "warn")
                    degraded = True
                    fallback_stages.add("extract")
                    findings.extend(
                        extract_chunk(DeterministicLLM(), extract_model, item)
                    )
                except ExtractError as exc:
                    warnings.append(f"extract chunk {item.idx} degraded: {exc}")
                    degraded = True
                    fallback_stages.add("extract")
                    findings.extend(
                        extract_chunk(DeterministicLLM(), extract_model, item)
                    )
                except Exception as exc:
                    if type(self.llm) is DeterministicLLM:
                        raise
                    warnings.append(f"extract chunk {item.idx} degraded: {exc}")
                    degraded = True
                    fallback_stages.add("extract")
                    findings.extend(
                        extract_chunk(DeterministicLLM(), extract_model, item)
                    )
            except EngineError as exc:
                warning = (
                    "stage extract fell back to deterministic extraction "
                    f"(engine: {exc.kind})"
                )
                warnings.append(warning)
                self._emit("extracting", warning, "warn")
                degraded = True
                fallback_stages.add("extract")
                findings.extend(
                    extract_chunk(DeterministicLLM(), extract_model, item)
                )
            except Exception as exc:
                if type(self.llm) is DeterministicLLM:
                    raise
                warnings.append(f"extract chunk {item.idx} degraded: {exc}")
                degraded = True
                fallback_stages.add("extract")
                findings.extend(extract_chunk(DeterministicLLM(), extract_model, item))

        synth_model = self._model("synthesize", "deterministic-synthesize")
        self._check_cancelled()
        called_stages.add("synthesize")
        self._emit("synthesizing", "synthesizing findings")
        synth_stats = {**selection_stats, "approx_tokens_in": approx_tokens_in}
        try:
            sections = synthesize(self.llm, synth_model, findings, conv, synth_stats)
            requested_success["synthesize"] = synth_model
        except EngineError as exc:
            warning = (
                "stage synthesize fell back to deterministic synthesis "
                f"(engine: {exc.kind})"
            )
            warnings.append(warning)
            self._emit("synthesizing", warning, "warn")
            degraded = True
            fallback_stages.add("synthesize")
            sections = synthesize(
                DeterministicLLM(), synth_model, findings, conv, synth_stats
            )
        except Exception as exc:
            if type(self.llm) is DeterministicLLM:
                raise
            warnings.append(f"synthesize degraded: {exc}")
            degraded = True
            fallback_stages.add("synthesize")
            sections = synthesize(
                DeterministicLLM(), synth_model, findings, conv, synth_stats
            )

        self._check_cancelled()
        target = self.target if self.target in ("chatgpt", "claude", "gemini", "generic") else "generic"
        if target != self.target:
            warnings.append(f"unknown target {self.target!r}; used generic")
            degraded = True
        self._emit("rendering", f"rendering for {target}")
        warnings.extend(self._event_warnings)
        if self._event_warnings:
            degraded = True
        model_chain = self._actual_model_chain(
            called_stages, fallback_stages, requested_success
        )
        stats = {
            **selection_stats,
            "approx_tokens_in": approx_tokens_in,
            "model_chain": model_chain,
            "warnings": warnings,
            "degraded": degraded,
            "elapsed_s": time.monotonic() - started,
        }
        try:
            capsule = build_capsule(sections, conv, coherent_tail(conv.turns), target, stats)
        except Exception as exc:
            warnings.append(f"render degraded: {exc}")
            stats.update(warnings=warnings, degraded=True)
            capsule = build_capsule(
                {"the_user": "- Rendering recovered mechanically."},
                Conversation("recovered", "Recovered input", conv.source, conv.turns),
                coherent_tail(conv.turns),
                "generic",
                stats,
            )
        event_warning_count = len(self._event_warnings)
        self._emit("done", "capsule ready")
        if len(self._event_warnings) > event_warning_count:
            capsule.warnings.extend(self._event_warnings[event_warning_count:])
            capsule.degraded = True
        return capsule

    def _actual_model_chain(
        self,
        called_stages: set[str],
        fallback_stages: set[str],
        requested_success: dict[str, str],
    ) -> list[str]:
        engine_chain = list(getattr(self.llm, "model_chain", []))
        deterministic = isinstance(self.llm, DeterministicLLM)
        result: list[str] = []
        for stage in ("select", "extract", "synthesize"):
            if stage not in called_stages:
                continue
            actual = [
                entry for entry in engine_chain if entry.startswith(f"{stage}=")
            ]
            if actual:
                result.extend(actual)
            elif deterministic:
                result.append(f"{stage}=deterministic")
            elif stage in requested_success:
                result.append(f"{stage}={requested_success[stage]}")
            if stage in fallback_stages:
                result.append(f"{stage}=deterministic")
        return list(dict.fromkeys(result))

    def _model(self, stage: str, fallback: str) -> str:
        chain = self.prefs.get(stage, [])
        return chain[0] if chain else fallback

    def _choose_conversation(
        self,
        convs: list[Conversation],
        conv_id: str | None,
        warnings: list[str],
    ) -> Conversation:
        if conv_id == "all":
            return Conversation(
                id="merged",
                title=f"Merged {len(convs)} conversations",
                source=convs[0].source,
                turns=[turn for conv in convs for turn in conv.turns],
            )
        if conv_id:
            found = next((conv for conv in convs if conv.id == conv_id), None)
            if found:
                return found
            warnings.append(f"conversation {conv_id!r} not found; used the largest conversation")
            return max(convs, key=lambda item: item.approx_tokens)
        if len(convs) == 1:
            return convs[0]
        if sum(conv.approx_tokens for conv in convs) >= self.budget:
            warnings.append("multiple conversations exceeded budget; used the largest conversation")
            return max(convs, key=lambda item: item.approx_tokens)
        return Conversation(
            id="merged",
            title=f"Merged {len(convs)} conversations",
            source=convs[0].source,
            turns=[turn for conv in convs for turn in conv.turns],
        )
