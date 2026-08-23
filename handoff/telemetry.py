"""Local timeline metrics and execution telemetry."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class TimelineEvent:
    """A single point in an execution timeline."""

    timestamp: int
    stage: str
    duration_ms: int
    model_name: Optional[str] = None
    tokens_in: int = 0
    tokens_out: int = 0
    memory_mb: float = 0.0
    status: str = "ok"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "stage": self.stage,
            "duration_ms": self.duration_ms,
            "model_name": self.model_name,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "memory_mb": self.memory_mb,
            "status": self.status,
        }


class ExecutionTimeline:
    """Records execution events and derives summary metrics."""

    def __init__(self, run_id: str = "default") -> None:
        self.run_id = run_id
        self._events: List[TimelineEvent] = []
        self._start_ns: Optional[int] = None

    def record_event(
        self,
        stage: str,
        duration_ms: int = 0,
        model_name: Optional[str] = None,
        tokens_in: int = 0,
        tokens_out: int = 0,
        memory_mb: float = 0.0,
        status: str = "ok",
    ) -> TimelineEvent:
        self._start_ns = time.monotonic_ns() if self._start_ns is None else self._start_ns
        timestamp = time.time_ns()
        event = TimelineEvent(
            timestamp=timestamp,
            stage=stage,
            duration_ms=duration_ms,
            model_name=model_name,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            memory_mb=memory_mb,
            status=status,
        )
        self._events.append(event)
        return event

    def get_timeline(self, run_id: str) -> List[TimelineEvent]:
        if run_id != self.run_id:
            return []
        return list(self._events)

    def summary(self) -> Dict[str, Any]:
        events = self._events
        total_duration_ms = sum(e.duration_ms for e in events)
        peak_memory_mb = max((e.memory_mb for e in events), default=0.0)
        total_tokens_in = sum(e.tokens_in for e in events)
        total_tokens_out = sum(e.tokens_out for e in events)

        stage_breakdown: Dict[str, Dict[str, Any]] = {}
        for e in events:
            bucket = stage_breakdown.setdefault(
                e.stage,
                {
                    "count": 0,
                    "total_duration_ms": 0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "peak_memory_mb": 0.0,
                    "statuses": [],
                },
            )
            bucket["count"] += 1
            bucket["total_duration_ms"] += e.duration_ms
            bucket["tokens_in"] += e.tokens_in
            bucket["tokens_out"] += e.tokens_out
            bucket["peak_memory_mb"] = max(bucket["peak_memory_mb"], e.memory_mb)
            bucket["statuses"].append(e.status)

        return {
            "run_id": self.run_id,
            "event_count": len(events),
            "total_duration_ms": total_duration_ms,
            "peak_memory_mb": peak_memory_mb,
            "total_tokens_in": total_tokens_in,
            "total_tokens_out": total_tokens_out,
            "stage_breakdown": stage_breakdown,
        }

    def clear(self) -> None:
        self._events.clear()
        self._start_ns = None
