"""Loopback-only stdlib server for the local handoff UI.

Uploads and runs live only in memory and are intentionally lost on restart.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import handoff.config as config
from handoff.config import (
    EXTRACT_BUDGET_TOKENS,
    FAST_PREFS,
    MAX_EXTRACT_BUDGET_TOKENS,
    STAGE_PREFS,
    TARGETS,
)
from handoff.deterministic import DeterministicLLM
from handoff.engine import ModelRunner, free_ram_gb, probe_models
from handoff.models import Capsule, RunEvent
from handoff.pipeline import Pipeline, PipelineCancelled
from handoff.sources import detect, parse_conversations
from handoff.sources.fixture import FIXTURE_TEXT

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_JSON_BYTES = 280 * 1024 * 1024
MAX_UPLOAD_CACHE_BYTES = 240 * 1024 * 1024
MAX_UPLOAD_CACHE_ENTRIES = 24
UPLOAD_TTL_S = 30 * 60
HEALTH_DEADLINE_S = 2.0
HEALTH_CACHE_S = 5.0
EVENT_LIMIT = 200
MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


class _ConfiguredFallbackLLM(DeterministicLLM):
    def __init__(self, warning: str):
        self.preflight_warning = warning


def _default_runner_factory(prefs: dict[str, list[str]], on_event):
    try:
        base_url = _base_url()
    except ValueError as exc:
        return _ConfiguredFallbackLLM(
            f"invalid HANDOFF_OLLAMA_URL: {exc}; using deterministic fallback"
        )
    return ModelRunner(prefs, on_event=on_event, base_url=base_url)


def _base_url() -> str:
    return config.ollama_base_url(
        os.environ.get("HANDOFF_OLLAMA_URL", config.OLLAMA_URL)
    )


@dataclass
class Job:
    id: str
    state: str = "queued"
    stage: str = "queued"
    events: list[tuple[int, dict]] = field(default_factory=list)
    event_index: int = 0
    capsule: Capsule | None = None
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def emit(self, event: RunEvent) -> None:
        with self.lock:
            self.stage = event.stage
            self.event_index += 1
            payload = event.as_dict()
            payload["index"] = self.event_index
            self.events.append((self.event_index, payload))
            if len(self.events) > EVENT_LIMIT:
                del self.events[:-EVENT_LIMIT]

    def public(self, after: int = 0) -> dict:
        with self.lock:
            result = {
                "run_id": self.id,
                "state": self.state,
                "stage": self.stage,
                "events": [event for index, event in self.events if index > after],
                "cursor": self.event_index,
            }
            if self.error:
                result["error"] = self.error
            if self.capsule:
                result["capsule"] = {
                    **asdict(self.capsule),
                    "savings_pct": self.capsule.savings_pct,
                }
            return result


@dataclass
class Upload:
    data: bytes
    created_at: float = field(default_factory=time.monotonic)


@dataclass
class AppState:
    runner_factory: object = _default_runner_factory
    uploads: dict[str, Upload] = field(default_factory=dict)
    upload_bytes: int = 0
    jobs: dict[str, Job] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    health_lock: threading.Lock = field(default_factory=threading.Lock)
    health_event: threading.Event | None = None
    health_refreshing: bool = False
    health_at: float = 0.0
    health_ollama: bool = False
    health_models: list[str] = field(default_factory=list)
    health_ram: float | None = None
    health_error: str | None = None
    health_generation: int = 0

    def store_upload(self, data: bytes) -> str:
        if len(data) > MAX_UPLOAD_CACHE_BYTES:
            raise OverflowError("upload exceeds cache capacity")
        now = time.monotonic()
        with self.lock:
            self._prune_uploads(now)
            while self.uploads and (
                len(self.uploads) >= MAX_UPLOAD_CACHE_ENTRIES
                or self.upload_bytes + len(data) > MAX_UPLOAD_CACHE_BYTES
            ):
                self._remove_upload(next(iter(self.uploads)))
            token = uuid.uuid4().hex
            self.uploads[token] = Upload(data, now)
            self.upload_bytes += len(data)
            return token

    def get_upload(self, token: str) -> bytes | None:
        now = time.monotonic()
        with self.lock:
            self._prune_uploads(now)
            item = self.uploads.get(token)
            return item.data if item else None

    def _prune_uploads(self, now: float) -> None:
        expired = [
            token
            for token, item in self.uploads.items()
            if now - item.created_at >= UPLOAD_TTL_S
        ]
        for token in expired:
            self._remove_upload(token)

    def _remove_upload(self, token: str) -> None:
        item = self.uploads.pop(token)
        self.upload_bytes -= len(item.data)

    def health_snapshot(self) -> tuple[bool, list[str], float | None, str | None]:
        now = time.monotonic()
        with self.health_lock:
            if now - self.health_at < HEALTH_CACHE_S:
                return (
                    self.health_ollama,
                    list(self.health_models),
                    self.health_ram,
                    self.health_error,
                )
            if not self.health_refreshing:
                self.health_refreshing = True
                self.health_generation += 1
                generation = self.health_generation
                self.health_event = threading.Event()
                threading.Thread(
                    target=self._refresh_health,
                    args=(generation, self.health_event),
                    daemon=True,
                    name="handoff-health",
                ).start()
            event = self.health_event
        if event:
            event.wait(HEALTH_DEADLINE_S)
        with self.health_lock:
            return (
                self.health_ollama,
                list(self.health_models),
                self.health_ram,
                self.health_error,
            )

    def _refresh_health(self, generation: int, event: threading.Event) -> None:
        deadline = time.monotonic() + HEALTH_DEADLINE_S

        def probe() -> None:
            try:
                base_url = _base_url()
            except ValueError as exc:
                models = []
                ollama = False
                config_error = str(exc)
            else:
                config_error = None
                try:
                    models = sorted(
                        probe_models(base_url, timeout=HEALTH_DEADLINE_S)
                    )
                except Exception:
                    models = []
                    ollama = False
                else:
                    ollama = True
            with self.health_lock:
                if generation != self.health_generation:
                    return
                self.health_models = models
                self.health_ollama = ollama
                self.health_error = config_error

        def ram() -> None:
            try:
                value = free_ram_gb()
            except Exception:
                value = float("inf")
            with self.health_lock:
                if generation != self.health_generation:
                    return
                self.health_ram = None if value == float("inf") else round(value, 1)

        workers = [
            threading.Thread(target=probe, daemon=True, name="handoff-health-models"),
            threading.Thread(target=ram, daemon=True, name="handoff-health-ram"),
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(max(0.0, deadline - time.monotonic()))
        with self.health_lock:
            if generation == self.health_generation:
                self.health_at = time.monotonic()
                self.health_refreshing = False
        event.set()


class Handler(BaseHTTPRequestHandler):
    state = AppState()

    def _json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message}, status)

    def _read_body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0:
            raise ValueError("invalid Content-Length")
        if length > limit:
            raise OverflowError("request body too large")
        return self.rfile.read(length)

    def _read_json(self) -> dict:
        self._require_json_content_type()
        raw = self._read_body(MAX_JSON_BYTES)
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("JSON body must be an object")
        return value

    def _require_json_content_type(self) -> None:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise TypeError("Content-Type must be application/json")

    def do_GET(self) -> None:
        if not self._valid_host():
            self._error(403, "forbidden host")
            return
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path in ("/", "/index.html"):
            self._serve_file(STATIC_DIR / "index.html")
        elif path.startswith("/static/"):
            self._serve_static(path.removeprefix("/static/"))
        elif path == "/api/health":
            self._health()
        elif path == "/api/sample":
            self._json({"data": FIXTURE_TEXT})
        elif path.startswith("/api/runs/"):
            self._get_run(path, parsed.query)
        elif path.startswith("/api/download/"):
            self._download(path.removeprefix("/api/download/"))
        else:
            self._error(404, "not found")

    def do_POST(self) -> None:
        if not self._valid_host():
            self._error(403, "forbidden host")
            return
        if not self._same_origin_request():
            self._error(403, "forbidden origin")
            return
        path = urlsplit(self.path).path
        try:
            if path == "/api/parse":
                self._parse()
            elif path == "/api/run":
                self._start_run()
            elif path.startswith("/api/runs/") and path.endswith("/cancel"):
                self._require_json_content_type()
                self._cancel(path)
            else:
                self._error(404, "not found")
        except OverflowError as exc:
            self._error(413, str(exc))
        except TypeError as exc:
            self._error(415, str(exc))
        except (ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._error(400, str(exc))

    def _valid_host(self) -> bool:
        host = self.headers.get("Host", "")
        try:
            parsed = urlsplit(f"//{host}")
            return (
                parsed.username is None
                and parsed.password is None
                and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        except ValueError:
            return False

    def _same_origin_request(self) -> bool:
        host = self.headers.get("Host", "").lower()
        for header in ("Origin", "Referer"):
            value = self.headers.get(header)
            if not value:
                continue
            try:
                parsed = urlsplit(value)
            except ValueError:
                return False
            if parsed.scheme != "http" or parsed.netloc.lower() != host:
                return False
        return True

    def _serve_static(self, relative: str) -> None:
        root = STATIC_DIR.resolve()
        candidate = (root / relative).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            self._error(403, "forbidden")
            return
        self._serve_file(candidate)

    def _serve_file(self, path: Path) -> None:
        try:
            body = path.read_bytes()
        except (OSError, ValueError):
            self._error(404, "not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", MIME_TYPES.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _health(self) -> None:
        ollama, models, ram, config_error = self.state.health_snapshot()
        self._json(
            {
                "ok": True,
                "ollama": ollama,
                "models": models,
                "free_ram_gb": ram,
                "config_error": config_error,
            }
        )

    def _parse(self) -> None:
        raw = self._read_body(MAX_UPLOAD_BYTES)
        kind = detect(raw)
        conversations = parse_conversations(raw, kind)
        token = self.state.store_upload(raw)
        self._json(
            {
                "kind": kind,
                "parse_token": token,
                "conversations": [self._conversation_summary(conv) for conv in conversations],
            }
        )

    @staticmethod
    def _conversation_summary(conv) -> dict:
        timestamps = [turn.ts for turn in conv.turns if turn.ts]
        return {
            "id": conv.id,
            "title": conv.title,
            "turns": len(conv.turns),
            "approx_tokens": conv.approx_tokens,
            "ts_first": timestamps[0] if timestamps else None,
            "ts_last": timestamps[-1] if timestamps else None,
        }

    def _start_run(self) -> None:
        body = self._read_json()
        target = body.get("target", "generic")
        if target not in TARGETS:
            raise ValueError("invalid target")
        budget = body.get("budget", EXTRACT_BUDGET_TOKENS)
        if (
            isinstance(budget, bool)
            or not isinstance(budget, int)
            or not 4000 <= budget <= MAX_EXTRACT_BUDGET_TOKENS
        ):
            raise ValueError(
                f"budget must be an integer from 4000 to {MAX_EXTRACT_BUDGET_TOKENS}"
            )
        fast = body.get("fast", False)
        if not isinstance(fast, bool):
            raise ValueError("fast must be boolean")
        raw = self._resolve_run_data(body)
        conv_id = body.get("conv_id")
        if conv_id is not None and not isinstance(conv_id, str):
            raise ValueError("conv_id must be a string")
        with self.state.lock:
            if any(job.state in ("queued", "running") for job in self.state.jobs.values()):
                self._error(409, "another run is already active")
                return
            job = Job(uuid.uuid4().hex)
            self.state.jobs[job.id] = job
        prefs_source = FAST_PREFS if fast else STAGE_PREFS
        prefs = {stage: list(chain) for stage, chain in prefs_source.items()}
        thread = threading.Thread(
            target=self._run_job,
            args=(job, raw, conv_id, target, budget, prefs),
            daemon=True,
            name=f"handoff-run-{job.id[:8]}",
        )
        thread.start()
        self._json({"run_id": job.id}, 202)

    def _resolve_run_data(self, body: dict) -> bytes:
        has_token = "parse_token" in body
        has_encoded = "data_b64" in body
        if has_token == has_encoded:
            raise ValueError("provide exactly one of parse_token or data_b64")
        if has_token:
            token = body["parse_token"]
            if not isinstance(token, str) or not token:
                raise ValueError("parse_token must be a non-empty string")
            raw = self.state.get_upload(token)
            if raw is None:
                raise ValueError("unknown parse_token")
            return raw
        encoded = body["data_b64"]
        if not isinstance(encoded, str) or not encoded:
            raise ValueError("data_b64 must be a non-empty base64 string")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("invalid data_b64") from exc
        if len(raw) > MAX_UPLOAD_BYTES:
            raise OverflowError("uploaded data too large")
        return raw

    def _run_job(
        self,
        job: Job,
        raw: bytes,
        conv_id: str | None,
        target: str,
        budget: int,
        prefs: dict[str, list[str]],
    ) -> None:
        with job.lock:
            job.state = "running"
            job.stage = "parsing"
        try:
            llm = self.state.runner_factory(prefs, job.emit)
            preflight_warning = getattr(llm, "preflight_warning", None)
            capsule = Pipeline(
                llm,
                prefs,
                budget=budget,
                target=target,
                on_event=job.emit,
                should_cancel=job.cancel.is_set,
            ).run(raw, conv_id=conv_id)
            if preflight_warning:
                capsule.warnings.append(preflight_warning)
                capsule.degraded = True
                job.emit(
                    RunEvent(
                        stage="done",
                        msg=preflight_warning,
                        kind="warn",
                        at=time.time(),
                    )
                )
            with job.lock:
                job.capsule = capsule
                job.state = "done"
                job.stage = "done"
        except PipelineCancelled:
            with job.lock:
                job.state = "cancelled"
                job.stage = "cancelled"
        except Exception as exc:
            with job.lock:
                job.state = "error"
                job.stage = "error"
                job.error = str(exc)

    def _job(self, run_id: str) -> Job | None:
        with self.state.lock:
            return self.state.jobs.get(run_id)

    def _get_run(self, path: str, query: str) -> None:
        run_id = path.removeprefix("/api/runs/").strip("/")
        if "/" in run_id:
            self._error(404, "run not found")
            return
        job = self._job(run_id)
        if not job:
            self._error(404, "run not found")
            return
        try:
            after = max(0, int(parse_qs(query).get("after", ["0"])[0]))
        except ValueError:
            self._error(400, "after must be an integer")
            return
        self._json(job.public(after))

    def _cancel(self, path: str) -> None:
        run_id = path.removeprefix("/api/runs/").removesuffix("/cancel").strip("/")
        job = self._job(run_id)
        if not job:
            self._error(404, "run not found")
            return
        job.cancel.set()
        self._json({"ok": True, "state": job.state})

    def _download(self, run_id: str) -> None:
        job = self._job(run_id.strip("/"))
        if not job:
            self._error(404, "run not found")
            return
        with job.lock:
            capsule = job.capsule
            state = job.state
        if state != "done" or capsule is None:
            self._error(409, "run is not done")
            return
        body = (capsule.markdown.rstrip() + "\n").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/markdown; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="handoff-{run_id[:8]}.md"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def make_server(port: int = 0, runner_factory=None) -> ThreadingHTTPServer:
    state = AppState(runner_factory=runner_factory or _default_runner_factory)
    handler = type("HandoffHandler", (Handler,), {"state": state})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def serve(port: int = config.PORT, runner_factory=None) -> None:
    httpd = make_server(port, runner_factory)
    address = f"http://127.0.0.1:{httpd.server_port}"
    print(f"handoff serving at {address}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


__all__ = ["Handler", "make_server", "serve", "FIXTURE_TEXT"]
