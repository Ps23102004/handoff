"""Serialized local-Ollama execution with RAM and failure-mode guardrails."""
from __future__ import annotations

import ctypes
import http.client
import json
import math
import platform
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import handoff.config as config
from handoff.models import RunEvent


class EngineError(Exception):
    """A model failure carrying stable routing context for pipeline fallback."""

    def __init__(self, message: str, *, kind: str, stage: str, model: str):
        super().__init__(message)
        self.kind = kind
        self.stage = stage
        self.model = model


class _ProtocolError(ValueError):
    """Internal marker for syntactically valid HTTP with invalid API data."""


class ModelProbeError(Exception):
    """Typed CLI preflight failure: unreachable, HTTP, or protocol."""

    def __init__(self, message: str, *, kind: str, status: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status


def free_ram_gb() -> float:
    """Return best available memory bytes as GiB, or infinity if unsupported."""
    system = platform.system()
    if system == "Darwin":
        try:
            output = subprocess.run(
                ["vm_stat"], capture_output=True, text=True, check=True, timeout=5
            ).stdout
            header = output.splitlines()[0] if output else ""
            match = re.search(r"page size of\s+(\d+)\s+bytes", header)
            if match:
                page_size = int(match.group(1))
            else:
                page_size = int(
                    subprocess.run(
                        ["sysctl", "-n", "hw.pagesize"],
                        capture_output=True,
                        text=True,
                        check=True,
                        timeout=5,
                    ).stdout.strip()
                )
            pages = 0
            for label in (
                "Pages free",
                "Pages inactive",
                "Pages speculative",
            ):
                value = re.search(rf"^{re.escape(label)}:\s+(\d+)\.", output, re.MULTILINE)
                if value:
                    pages += int(value.group(1))
            return pages * page_size / (1024 ** 3)
        except (OSError, ValueError, subprocess.SubprocessError):
            return float("inf")
    if system == "Linux":
        try:
            text = Path("/proc/meminfo").read_text(encoding="ascii")
            match = re.search(r"^MemAvailable:\s+(\d+)\s+kB", text, re.MULTILINE)
            return int(match.group(1)) * 1024 / (1024 ** 3) if match else float("inf")
        except (OSError, ValueError):
            return float("inf")
    if system == "Windows":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("memory_load", ctypes.c_ulong),
                ("total_phys", ctypes.c_ulonglong),
                ("avail_phys", ctypes.c_ulonglong),
                ("total_page_file", ctypes.c_ulonglong),
                ("avail_page_file", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong),
                ("avail_virtual", ctypes.c_ulonglong),
                ("avail_extended_virtual", ctypes.c_ulonglong),
            ]

        try:
            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return float("inf")
            return status.avail_phys / (1024 ** 3)
        except (AttributeError, OSError):
            return float("inf")
    return float("inf")


def _json_request(
    base_url: str,
    path: str,
    payload: dict | None = None,
    *,
    timeout: float,
) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    try:
        value = json.loads(raw or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _ProtocolError("Ollama response was not valid JSON") from exc
    if not isinstance(value, dict):
        raise _ProtocolError("Ollama response was not an object")
    return value


def installed_models(
    base_url: str = config.OLLAMA_URL, *, timeout: float = 2.0
) -> set[str]:
    """Fast `/api/tags` probe used by CLI preflight and live model display."""
    payload = _json_request(base_url.rstrip("/"), "/api/tags", timeout=timeout)
    rows = payload.get("models", [])
    if not isinstance(rows, list):
        raise _ProtocolError("models field was not an array")
    models: set[str] = set()
    for item in rows:
        if not isinstance(item, dict):
            raise _ProtocolError("model entry was not an object")
        name = item.get("name") or item.get("model")
        if not isinstance(name, str) or not name:
            raise _ProtocolError("model entry had no string name")
        models.add(name)
        if name.endswith(":latest"):
            models.add(name.removesuffix(":latest"))
    return models


def probe_models(
    base_url: str = config.OLLAMA_URL, *, timeout: float = 2.0
) -> set[str]:
    """Probe tags while preserving whether Ollama was unreachable or answered."""
    try:
        return installed_models(base_url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
        raise ModelProbeError(
            f"/api/tags returned HTTP {status}", kind="http", status=status
        ) from exc
    except _ProtocolError as exc:
        raise ModelProbeError(str(exc), kind="protocol") from exc
    except (
        urllib.error.URLError,
        socket.timeout,
        TimeoutError,
        ConnectionError,
        OSError,
    ) as exc:
        raise ModelProbeError(str(exc), kind="unreachable") from exc


class RAMGovernor:
    """Best-effort memory gate; never trusts `/api/ps` as a ready signal.

    Ollama may report stale residency and may acknowledge unload while retaining
    memory. Consequently `/api/ps` is used only to choose unload candidates;
    successful streaming generation remains the sole proof a model is ready.
    """

    def __init__(self, base_url: str = config.OLLAMA_URL, on_event=None):
        self.base_url = base_url.rstrip("/")
        self.on_event = on_event

    def clearance(self, need_gb: float, keep_clear: float = config.KEEP_CLEAR_GB) -> bool:
        if need_gb < 1:
            return True
        return free_ram_gb() >= need_gb + keep_clear

    def make_room(self, need_gb: float) -> bool:
        if self.clearance(need_gb):
            return True
        try:
            running = _json_request(self.base_url, "/api/ps", timeout=5).get("models", [])
        except Exception:
            running = []
        for item in running if isinstance(running, list) else []:
            if not isinstance(item, dict):
                continue
            model = item.get("name") or item.get("model")
            resident = config.RATES.get(str(model), (0.0, 0.0, 8.0))[2]
            if not model or resident < 1:
                continue
            try:
                _json_request(
                    self.base_url,
                    "/api/generate",
                    {"model": model, "keep_alive": 0},
                    timeout=10,
                )
            except Exception:
                pass
            if self.clearance(need_gb):
                return True
        return self.clearance(need_gb)


class ModelRunner:
    """One-run, strictly serialized Ollama adapter implementing the LLM seam."""

    def __init__(
        self,
        prefs: dict[str, list[str]],
        on_event=None,
        base_url: str = config.OLLAMA_URL,
    ):
        self.prefs = {stage: list(models) for stage, models in prefs.items()}
        self.on_event = on_event
        self.base_url = base_url.rstrip("/")
        self.governor = RAMGovernor(self.base_url, on_event)
        self._lock = threading.Lock()
        self._model_chain: list[str] = []

    @property
    def model_chain(self) -> list[str]:
        return list(self._model_chain)

    def _emit(self, stage: str, msg: str, kind: str = "model") -> None:
        if not self.on_event:
            return
        try:
            self.on_event(RunEvent(stage=stage, msg=msg, kind=kind, at=time.time()))
        except Exception:
            pass

    @staticmethod
    def _stage(hint: str) -> str:
        return hint.split(":", 1)[1] if hint.startswith("stage:") else (hint or "unknown")

    def _available(self, stage: str, model: str) -> set[str]:
        try:
            return installed_models(self.base_url, timeout=10)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise EngineError(
                f"model listing failed with HTTP {exc.code}",
                kind="network",
                stage=stage,
                model=model,
            ) from exc
        except _ProtocolError as exc:
            raise EngineError(
                f"invalid model listing: {exc}",
                kind="protocol",
                stage=stage,
                model=model,
            ) from exc
        except (OSError, ValueError, urllib.error.URLError) as exc:
            raise EngineError(
                f"could not list local models: {exc}",
                kind="network",
                stage=stage,
                model=model,
            ) from exc

    def _resolve(
        self,
        model: str,
        stage: str,
        *,
        exclude: set[str] | None = None,
    ) -> tuple[str, set[str]]:
        excluded = exclude or set()
        available = self._available(stage, model)
        if model in available and model not in excluded:
            return model, available
        replacement = next(
            (
                candidate
                for candidate in self.prefs.get(stage, [])
                if candidate in available and candidate not in excluded
            ),
            None,
        )
        if replacement is None:
            raise EngineError(
                f"no installed model can replace {model!r}",
                kind="missing",
                stage=stage,
                model=model,
            )
        if replacement != model:
            self._emit(stage, f"substituted {model}→{replacement}")
        return replacement, available

    def _ram_fit(
        self, model: str, stage: str, available: set[str]
    ) -> str:
        need = config.RATES.get(model, (0.0, 0.0, 8.0))[2]
        if need < 1 or self.governor.clearance(need) or self.governor.make_room(need):
            return model
        candidates = [
            candidate
            for candidate in self.prefs.get(stage, [])
            if candidate in available
            and candidate != model
            and config.RATES.get(candidate, (0.0, 0.0, 8.0))[2] < need
        ]
        for candidate in candidates:
            candidate_need = config.RATES.get(candidate, (0.0, 0.0, 8.0))[2]
            if self.governor.clearance(candidate_need):
                self._emit(stage, f"substituted {model}→{candidate} for RAM", "ram")
                return candidate
        raise EngineError(
            f"insufficient RAM for {model}", kind="ram", stage=stage, model=model
        )

    @staticmethod
    def _set_stream_timeout(response, timeout: float) -> None:
        candidates = (
            getattr(getattr(response, "fp", None), "raw", None),
            getattr(response, "fp", None),
        )
        for candidate in candidates:
            sock = getattr(candidate, "_sock", None)
            if sock is not None:
                sock.settimeout(timeout)
                return

    def _stream_generate(
        self, model: str, prompt: str, json_mode: bool, stage: str
    ) -> tuple[str, dict, float]:
        body = {
            "model": model,
            "prompt": prompt,
            "stream": True,
            "think": False,
            "options": {"num_predict": 1500},
        }
        if json_mode:
            body["format"] = "json"
        request = urllib.request.Request(
            self.base_url + "/api/generate",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        deadline = config.deadline_s(model, len(prompt))
        patience = max(0.05, deadline / 2)
        started = time.monotonic()
        chunks: list[str] = []
        final: dict = {}
        with urllib.request.urlopen(request, timeout=deadline) as response:
            self._set_stream_timeout(response, patience)
            last_response = time.monotonic()
            while True:
                try:
                    raw = response.readline()
                except (socket.timeout, TimeoutError) as exc:
                    raise EngineError(
                        f"stream stalled for {patience:.2f}s",
                        kind="stall",
                        stage=stage,
                        model=model,
                    ) from exc
                if not raw:
                    break
                if time.monotonic() - last_response > patience:
                    raise EngineError(
                        f"stream stalled for {patience:.2f}s",
                        kind="stall",
                        stage=stage,
                        model=model,
                    )
                try:
                    item = json.loads(raw)
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise EngineError(
                        "invalid streaming JSON",
                        kind="protocol",
                        stage=stage,
                        model=model,
                    ) from exc
                if not isinstance(item, dict):
                    raise EngineError(
                        "stream item was not an object",
                        kind="protocol",
                        stage=stage,
                        model=model,
                    )
                if item.get("error"):
                    raise EngineError(
                        str(item["error"]), kind="protocol", stage=stage, model=model
                    )
                if "done" in item and not isinstance(item["done"], bool):
                    raise EngineError(
                        "stream done flag must be boolean",
                        kind="protocol",
                        stage=stage,
                        model=model,
                    )
                if "response" in item:
                    if not isinstance(item["response"], str):
                        raise EngineError(
                            "stream response must be a string",
                            kind="protocol",
                            stage=stage,
                            model=model,
                        )
                    chunks.append(item["response"])
                    last_response = time.monotonic()
                if item.get("done"):
                    final = item
                    break
        if not final.get("done"):
            raise ConnectionResetError("stream ended before a done object")
        return "".join(chunks), final, max(time.monotonic() - started, 1e-9)

    def generate(
        self,
        model: str,
        prompt: str,
        *,
        json_mode: bool = False,
        hint: str = "",
    ) -> str:
        stage = self._stage(hint)
        with self._lock:
            active, available = self._resolve(model, stage)
            active = self._ram_fit(active, stage, available)
            network_retries = 0
            missing_retries = 0
            empty_retries = 0
            current_prompt = prompt
            while True:
                try:
                    text, final, elapsed = self._stream_generate(
                        active, current_prompt, json_mode, stage
                    )
                except urllib.error.HTTPError as exc:
                    exc.close()
                    if exc.code == 404 and missing_retries == 0:
                        missing_retries += 1
                        active, available = self._resolve(
                            active, stage, exclude={active}
                        )
                        active = self._ram_fit(active, stage, available)
                        continue
                    kind = "missing" if exc.code == 404 else "network"
                    raise EngineError(
                        f"generate failed with HTTP {exc.code}",
                        kind=kind,
                        stage=stage,
                        model=active,
                    ) from exc
                except EngineError:
                    raise
                except (socket.timeout, TimeoutError) as exc:
                    raise EngineError(
                        "model stalled before streaming content",
                        kind="stall",
                        stage=stage,
                        model=active,
                    ) from exc
                except (
                    urllib.error.URLError,
                    ConnectionError,
                    ConnectionResetError,
                    http.client.IncompleteRead,
                    http.client.RemoteDisconnected,
                    OSError,
                ) as exc:
                    if isinstance(exc, urllib.error.URLError) and isinstance(
                        exc.reason, (socket.timeout, TimeoutError)
                    ):
                        raise EngineError(
                            "model stalled before streaming content",
                            kind="stall",
                            stage=stage,
                            model=active,
                        ) from exc
                    if network_retries == 0:
                        network_retries += 1
                        continue
                    raise EngineError(
                        f"network failure: {exc}",
                        kind="network",
                        stage=stage,
                        model=active,
                    ) from exc
                count_keys = ("prompt_eval_count", "eval_count")
                for key in count_keys:
                    value = final.get(key, 0)
                    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                        raise EngineError(
                            f"invalid {key} metric",
                            kind="protocol",
                            stage=stage,
                            model=active,
                        )
                for key in ("prompt_eval_duration", "eval_duration"):
                    if key not in final:
                        continue
                    value = final[key]
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(float(value))
                        or value < 0
                    ):
                        raise EngineError(
                            f"invalid {key} metric",
                            kind="protocol",
                            stage=stage,
                            model=active,
                        )
                if not text.strip():
                    if empty_retries == 0:
                        empty_retries += 1
                        current_prompt = prompt + "\n\n(Reply with actual content, not empty.)"
                        continue
                    raise EngineError(
                        "model returned empty content twice",
                        kind="empty",
                        stage=stage,
                        model=active,
                    )
                entry = f"{stage}={active}"
                if entry not in self._model_chain:
                    self._model_chain.append(entry)
                count = final.get("prompt_eval_count", 0) + final.get("eval_count", 0)
                speed = f", {count / elapsed:.1f} tok/s" if count else ""
                self._emit(stage, f"stage done via {active}{speed}")
                return text

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        stage = "select"
        with self._lock:
            try:
                response = _json_request(
                    self.base_url,
                    "/api/embed",
                    {"model": model, "input": texts},
                    timeout=120 + 5 * len(texts),
                )
            except urllib.error.HTTPError as exc:
                exc.close()
                kind = "missing" if exc.code == 404 else "network"
                raise EngineError(
                    f"embed failed with HTTP {exc.code}",
                    kind=kind,
                    stage=stage,
                    model=model,
                ) from exc
            except _ProtocolError as exc:
                raise EngineError(
                    f"invalid embed response: {exc}",
                    kind="protocol",
                    stage=stage,
                    model=model,
                ) from exc
            except (OSError, ValueError, urllib.error.URLError) as exc:
                raise EngineError(
                    f"embed failed: {exc}",
                    kind="network",
                    stage=stage,
                    model=model,
                ) from exc
            vectors = response.get("embeddings")
            if not isinstance(vectors, list) or len(vectors) != len(texts):
                raise EngineError(
                    "embedding count mismatch",
                    kind="protocol",
                    stage=stage,
                    model=model,
                )
            cleaned: list[list[float]] = []
            width: int | None = None
            for vector in vectors:
                if not isinstance(vector, list) or not vector or not all(
                    isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and math.isfinite(float(value))
                    for value in vector
                ):
                    raise EngineError(
                        "invalid embedding vector",
                        kind="protocol",
                        stage=stage,
                        model=model,
                    )
                if width is None:
                    width = len(vector)
                elif len(vector) != width:
                    raise EngineError(
                        "ragged embedding vectors",
                        kind="protocol",
                        stage=stage,
                        model=model,
                    )
                cleaned.append([float(value) for value in vector])
            entry = f"select={model}"
            if entry not in self._model_chain:
                self._model_chain.append(entry)
            return cleaned
