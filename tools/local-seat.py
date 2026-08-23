#!/usr/bin/env python3
"""Bounded, lifecycle-owned local-model seats for handoff development.

The runner deliberately does not apply model output.  It validates a complete
review/patch envelope, writes only redacted metadata, and always gives the
existing llm-session manager ownership of model loading and cleanup.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
SESSION = Path(os.environ.get("HANDOFF_LLM_SESSION", Path.home() / ".local/bin/llm-session"))
OLLAMA = os.environ.get("HANDOFF_SEAT_OLLAMA_URL", "http://127.0.0.1:11434")
LOG = Path(os.environ.get("HANDOFF_SEAT_LOG", Path.home() / ".cache/handoff/local-seat.jsonl"))
MAX_PROMPT = 96_000
MAX_OUTPUT = 2_000_000
STATUSES = {
    "passed", "model_failed", "contract_failed", "timed_out",
    "cleanup_failed", "blocked_by_existing_runner",
}


class SeatError(Exception):
    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _run(argv: list[str], timeout: float = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, text=True, capture_output=True, timeout=timeout, check=False)


def _session_status() -> tuple[bool, str]:
    if not SESSION.is_file():
        raise SeatError("model_failed", f"llm-session missing: {SESSION}")
    result = _run([str(SESSION), "status"])
    text = result.stdout + result.stderr
    if result.returncode:
        raise SeatError("model_failed", "llm-session status failed")
    folded = text.casefold()
    clean = "loc lease: none" in folded and "resident runners: 0" in folded
    return clean, text


def _metadata(task: str, model: str, transport: str, prompt: bytes) -> dict:
    return {
        "version": 1,
        "task_sha256": hashlib.sha256(task.encode("utf-8")).hexdigest(),
        "model": model,
        "transport": transport,
        "prompt_sha256": hashlib.sha256(prompt).hexdigest(),
        "prompt_bytes": len(prompt),
        "started_at": time.time(),
    }


def _log(record: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    safe = {k: v for k, v in record.items() if k not in {"prompt", "output", "source", "detail"}}
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(safe, sort_keys=True) + "\n")


def _validate_envelope(raw: str, expected: str, allowed: set[str]) -> dict:
    stripped = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", stripped, re.DOTALL | re.IGNORECASE)
    if fenced:
        stripped = fenced.group(1).strip()
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise SeatError("contract_failed", f"invalid JSON envelope: {exc.msg}") from exc
    if not isinstance(value, dict) or value.get("version") != 1 or value.get("kind") != expected:
        raise SeatError("contract_failed", "expected version=1 and matching envelope kind")
    if expected == "review":
        if value.get("verdict") not in {"pass", "fail"} or not isinstance(value.get("findings"), list):
            raise SeatError("contract_failed", "review requires verdict pass|fail and findings list")
    else:
        files = value.get("files")
        if not isinstance(files, list) or not files:
            raise SeatError("contract_failed", "patch requires a non-empty files list")
        for item in files:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not isinstance(item.get("content"), str):
                raise SeatError("contract_failed", "each patch file requires string path/content")
            path = item["path"]
            if path.startswith("/") or ".." in Path(path).parts or path not in allowed:
                raise SeatError("contract_failed", f"path outside packet: {path}")
    return value


def _prompt(args: argparse.Namespace) -> bytes:
    if args.inline is not None:
        text = args.inline
    elif args.prompt_file:
        text = Path(args.prompt_file).read_text(encoding="utf-8")
    else:
        raise SeatError("contract_failed", "provide --inline or --prompt-file")
    data = text.encode("utf-8")
    if not data or len(data) > MAX_PROMPT:
        raise SeatError("contract_failed", f"prompt must be 1..{MAX_PROMPT} bytes")
    return data


def _validate_inputs(args: argparse.Namespace) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_.:/-]+", args.model):
        raise SeatError("contract_failed", "model tag contains unsafe characters")
    parsed = urllib.parse.urlsplit(OLLAMA)
    if (parsed.scheme not in {"http", "https"} or parsed.hostname not in
            {"127.0.0.1", "localhost", "::1"} or parsed.username or
            parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise SeatError("contract_failed", "Ollama URL must be an HTTP(S) loopback origin")


def _start(model: str, owner: int, timeout: int, allow_slow: bool, wall_timeout: float) -> None:
    command = [str(SESSION), "--owner-pid", str(owner), "--warmup-timeout", str(timeout)]
    if allow_slow:
        command.append("--allow-slow")
    command += ["start", model]
    try:
        result = _run(command, timeout=max(.1, min(timeout + 30, wall_timeout)))
    except subprocess.TimeoutExpired as exc:
        raise SeatError("timed_out", "model warmup exceeded total deadline") from exc
    except OSError as exc:
        raise SeatError("model_failed", f"could not launch llm-session: {type(exc).__name__}") from exc
    if result.returncode == 73:
        raise SeatError("blocked_by_existing_runner", "llm-session lease is already owned")
    if result.returncode:
        raise SeatError("model_failed", "model warmup failed")


def _lease_owner() -> int | None:
    state_path = Path(os.environ.get("HANDOFF_LLM_STATE", Path.home() / ".cache/llm-session/state.json"))
    try:
        value = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    owner = value.get("owner_pid") if isinstance(value, dict) else None
    return owner if isinstance(owner, int) and owner > 0 else None


def _stop_owned(owner: int) -> bool:
    """Stop only a lease owned by this process; never touch an unowned runner."""
    if _lease_owner() != owner:
        try:
            return _session_status()[0]
        except SeatError:
            return False
    try:
        result = _run([str(SESSION), "--owner-pid", str(owner), "stop"], timeout=35)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode:
        time.sleep(3)
        try:
            result = _run([str(SESSION), "--owner-pid", str(owner), "stop"], timeout=35)
        except (OSError, subprocess.TimeoutExpired):
            return False
    try:
        clean, _ = _session_status()
    except SeatError:
        return False
    return result.returncode == 0 and clean


def _set_read_timeout(response, seconds: float) -> None:
    """Best-effort urllib socket deadline; CPython's response stack is private."""
    try:
        response.fp.raw._sock.settimeout(max(.1, seconds))
    except AttributeError:
        pass


def _direct(model: str, prompt: bytes, expected: str, first_timeout: int, total_timeout: float) -> str:
    schema = ({"version": 1, "kind": "review", "verdict": "pass", "findings": []}
              if expected == "review" else
              {"version": 1, "kind": "patch", "files": [{"path": "allowed/path", "content": "complete file"}]})
    payload = json.dumps({
        "model": model,
        "prompt": prompt.decode("utf-8"),
        "system": "Return only one complete JSON object matching this envelope shape: " + json.dumps(schema),
        "stream": True,
        "think": False,
        "format": "json",
        "keep_alive": 0,
        "options": {"num_predict": 8192},
    }).encode()
    request = urllib.request.Request(
        OLLAMA + "/api/generate", data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    start = time.monotonic()
    chunks: list[str] = []
    complete = False
    size = 0
    try:
        with urllib.request.urlopen(request, timeout=min(first_timeout, total_timeout)) as response:
            while True:
                remaining = total_timeout - (time.monotonic() - start)
                if remaining <= 0:
                    raise SeatError("timed_out", "direct seat exceeded total timeout")
                _set_read_timeout(response, min(first_timeout, remaining))
                line = response.readline(MAX_OUTPUT + 1)
                if not line:
                    break
                try:
                    row = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise SeatError("contract_failed", "malformed Ollama stream") from exc
                if not isinstance(row, dict) or not isinstance(row.get("done", False), bool):
                    raise SeatError("contract_failed", "invalid Ollama stream object")
                piece = row.get("response", "")
                if not isinstance(piece, str):
                    raise SeatError("contract_failed", "non-string Ollama response")
                chunks.append(piece)
                size += len(piece.encode("utf-8"))
                if size > MAX_OUTPUT:
                    raise SeatError("contract_failed", "model output exceeded size cap")
                if row.get("done"):
                    complete = True
                    break
    except SeatError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        status = "timed_out" if isinstance(exc, TimeoutError) else "model_failed"
        raise SeatError(status, f"direct transport failed: {type(exc).__name__}") from exc
    if not complete:
        raise SeatError("contract_failed", "Ollama stream ended without done=true")
    return "".join(chunks)


def _claude(model: str, prompt: bytes, first_timeout: int, total_timeout: int) -> str:
    loc = os.environ.get("HANDOFF_LOC_COMMAND")
    if loc:
        cmd = [
            loc, "medium", "--model", model, "--print", "--verbose",
            "--output-format", "stream-json", "--no-session-persistence", "--", prompt.decode("utf-8")
        ]
        process = subprocess.Popen(
            cmd, cwd=ROOT, text=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=0, start_new_session=True,
        )
    else:
        script = (
            "source ~/.zshrc >/dev/null 2>&1; "
            "loc medium --model " + shlex.quote(model) + " --print --verbose "
            "--output-format stream-json --no-session-persistence -- \"$1\""
        )
        process = subprocess.Popen(
            ["/bin/zsh", "-c", script, "local-seat", prompt.decode("utf-8")],
            cwd=ROOT, text=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=0, start_new_session=True,
        )
    assert process.stdout is not None
    os.set_blocking(process.stdout.fileno(), False)
    watch = selectors.DefaultSelector()
    watch.register(process.stdout, selectors.EVENT_READ)
    started = last_event = time.monotonic()
    saw_event = False
    result_text: str | None = None
    output_bytes = 0
    buffered = bytearray()
    def consume_line(raw_line: bytes) -> None:
        nonlocal saw_event, last_event, result_text
        try:
            line = raw_line.decode("utf-8")
            event = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return  # LOC lifecycle notices are not Claude events.
        if not isinstance(event, dict):
            return
        saw_event = True
        last_event = time.monotonic()
        if event.get("type") == "result" and isinstance(event.get("result"), str):
            result_text = event["result"]
    def consume_bytes(data: bytes) -> None:
        nonlocal output_bytes
        output_bytes += len(data)
        if output_bytes > MAX_OUTPUT:
            raise SeatError("contract_failed", "claude output exceeded size cap")
        buffered.extend(data)
        while b"\n" in buffered:
            raw_line, _, remainder = buffered.partition(b"\n")
            buffered[:] = remainder
            consume_line(raw_line)
    def drain() -> None:
        while True:
            try:
                data = os.read(process.stdout.fileno(), 65536)
            except BlockingIOError:
                return
            if not data:
                return
            consume_bytes(data)
    try:
        while True:
            now = time.monotonic()
            total_remaining = total_timeout - (now - started)
            progress_remaining = first_timeout - (now - last_event)
            if total_remaining <= 0:
                raise SeatError("timed_out", "claude seat exceeded total timeout")
            if progress_remaining <= 0:
                label = "no-progress" if saw_event else "first-event"
                raise SeatError("timed_out", f"claude seat exceeded {label} timeout")
            events = watch.select(timeout=max(.001, min(1, total_remaining, progress_remaining)))
            for key, _ in events:
                drain()
            if process.poll() is not None:
                drain()
                if buffered:
                    consume_line(bytes(buffered))
                    buffered.clear()
                break
        if process.returncode:
            raise SeatError("model_failed", f"claude transport exited {process.returncode}")
        if result_text is None:
            raise SeatError("contract_failed", "claude stream ended without a complete result")
        return result_text
    except SeatError:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired as exc:
                raise SeatError("cleanup_failed", "claude/LOC did not exit after graceful interrupt") from exc
        raise
    finally:
        watch.close()
        process.stdout.close()


def cmd_run(args: argparse.Namespace) -> int:
    prompt = b""
    record: dict = {}
    owner = os.getpid()
    lifecycle_attempted = False
    lifecycle_acquired = False
    status = "model_failed"
    detail = "seat did not start"
    exit_code = 1
    try:
        _validate_inputs(args)
        prompt = _prompt(args)
        record = _metadata(args.task, args.model, args.transport, prompt)
        if not (1 <= args.first_event_timeout <= 3600 and 1 <= args.total_timeout <= 7200
                and 1 <= args.warmup_timeout <= 3600):
            raise SeatError("contract_failed", "timeouts must be positive and within safety bounds")
        clean, _ = _session_status()
        if not clean:
            raise SeatError("blocked_by_existing_runner", "pre-seat baseline is not empty")
        if args.transport == "direct":
            lifecycle_attempted = True
            deadline = time.monotonic() + args.total_timeout
            _start(args.model, owner, args.warmup_timeout, args.allow_slow, args.total_timeout)
            lifecycle_acquired = True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SeatError("timed_out", "warmup consumed total deadline")
            raw = _direct(args.model, prompt, args.expect, args.first_event_timeout, remaining)
        else:
            raw = _claude(args.model, prompt, args.first_event_timeout, args.total_timeout)
        allowed_set = {p.strip() for item in args.allow for p in item.split(",") if p.strip()}
        envelope = _validate_envelope(raw, args.expect, allowed_set)
        status, detail = "passed", "complete envelope validated; no files applied"
        if args.output:
            Path(args.output).write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(envelope, indent=2))
        exit_code = 0
    except SeatError as exc:
        status, detail = exc.status, exc.detail
        print(f"local-seat: {status}: {detail}", file=sys.stderr)
        exit_code = 73 if status == "blocked_by_existing_runner" else 1
    finally:
        cleanup_ok = True
        if lifecycle_attempted:
            owns_lease = lifecycle_acquired or _lease_owner() == owner
            if owns_lease:
                cleanup_ok = _stop_owned(owner)
            else:
                try:
                    baseline_clean = _session_status()[0]
                except SeatError:
                    baseline_clean = False
                # A raced owner is not ours to clean and must retain the typed
                # contention result. Only an unexplained dirty baseline is a
                # cleanup failure.
                cleanup_ok = baseline_clean or status == "blocked_by_existing_runner"
        elif args.transport == "claude" and record:
            try:
                cleanup_ok = _session_status()[0]
            except SeatError:
                cleanup_ok = False
        if not cleanup_ok:
            status, detail = "cleanup_failed", "owned runner or lease remains"
            exit_code = 1
        if record:
            record.update(status=status, detail=detail, elapsed_s=round(time.time() - record["started_at"], 3))
            _log(record)
    return exit_code


def cmd_status(args: argparse.Namespace) -> int:
    try:
        clean, output = _session_status()
    except SeatError as exc:
        print(exc.detail, file=sys.stderr)
        return 1
    print(output, end="" if output.endswith("\n") else "\n")
    return 0 if clean or not args.expect_clean else 1


def cmd_cleanup(_args: argparse.Namespace) -> int:
    # A separate cleanup process cannot inherit a prior PID/start-time lease.
    # It is intentionally diagnostic-only rather than unloading an unowned model.
    try:
        clean, _ = _session_status()
    except SeatError:
        return 1
    if not clean:
        print("local-seat: cleanup refused; no seat-owned live lease", file=sys.stderr)
        return 1
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--transport", choices=("claude", "direct"), required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--task", required=True)
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--inline")
    source.add_argument("--prompt-file")
    run.add_argument("--expect", choices=("review", "patch"), default="review")
    run.add_argument("--allow", action="append", default=[])
    run.add_argument("--no-apply", action="store_true", help="documented v1 behavior; output is never applied")
    run.add_argument("--output")
    run.add_argument("--first-event-timeout", type=int, default=90)
    run.add_argument("--total-timeout", type=int, default=300)
    run.add_argument("--warmup-timeout", type=int, default=90)
    run.add_argument("--allow-slow", action="store_true")
    run.set_defaults(func=cmd_run)
    status = sub.add_parser("status")
    status.add_argument("--expect-clean", action="store_true")
    status.set_defaults(func=cmd_status)
    cleanup = sub.add_parser("cleanup")
    cleanup.set_defaults(func=cmd_cleanup)
    return root


if __name__ == "__main__":
    arguments = parser().parse_args()
    raise SystemExit(arguments.func(arguments))
