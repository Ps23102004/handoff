#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import subprocess
import time

PATH = Path(__file__).with_name("local-seat.py")
SPEC = importlib.util.spec_from_file_location("local_seat", PATH)
seat = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(seat)


class Args:
    transport = "direct"
    model = "gemma4:e2b-mlx"
    task = "test"
    inline = "review"
    prompt_file = None
    expect = "review"
    allow = []
    no_apply = True
    output = None
    first_event_timeout = 1
    total_timeout = 2
    warmup_timeout = 1
    allow_slow = False


class SeatTests(unittest.TestCase):
    def test_real_status_format_is_case_insensitive(self):
        result = mock.Mock(returncode=0, stdout="LOC lease: none\nresident runners: 0\n", stderr="")
        with mock.patch.object(seat, "SESSION", PATH), \
             mock.patch.object(seat, "_run", return_value=result):
            self.assertTrue(seat._session_status()[0])

    def test_review_envelope(self):
        value = seat._validate_envelope(
            '{"version":1,"kind":"review","verdict":"pass","findings":[]}',
            "review", set(),
        )
        self.assertEqual(value["verdict"], "pass")

    def test_single_json_fence_is_tolerated_but_prose_is_not(self):
        raw = '```json\n{"version":1,"kind":"review","verdict":"pass","findings":[]}\n```'
        self.assertEqual(seat._validate_envelope(raw, "review", set())["verdict"], "pass")
        with self.assertRaises(seat.SeatError):
            seat._validate_envelope("Here: " + raw, "review", set())

    def test_invalid_and_truncated_envelopes(self):
        for raw in ('{"version":1', '[]', '{"version":2,"kind":"review"}'):
            with self.subTest(raw=raw), self.assertRaises(seat.SeatError):
                seat._validate_envelope(raw, "review", set())

    def test_patch_paths_are_packet_bounded(self):
        good = json.dumps({"version": 1, "kind": "patch", "files": [{"path": "a.py", "content": "x"}]})
        self.assertEqual(seat._validate_envelope(good, "patch", {"a.py"})["files"][0]["path"], "a.py")
        for path in ("../a.py", "/tmp/a.py", "other.py"):
            raw = json.dumps({"version": 1, "kind": "patch", "files": [{"path": path, "content": "x"}]})
            with self.subTest(path=path), self.assertRaises(seat.SeatError):
                seat._validate_envelope(raw, "patch", {"a.py"})

    def test_blocked_baseline_never_starts(self):
        with mock.patch.object(seat, "_session_status", return_value=(False, "busy")), \
             mock.patch.object(seat, "_start") as start:
            self.assertEqual(seat.cmd_run(Args()), 73)
            start.assert_not_called()

    def test_success_starts_validates_and_cleans(self):
        response = '{"version":1,"kind":"review","verdict":"pass","findings":[]}'
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(seat, "LOG", Path(temp) / "log.jsonl"), \
             mock.patch.object(seat, "_session_status", return_value=(True, "clean")), \
             mock.patch.object(seat, "_start") as start, \
             mock.patch.object(seat, "_direct", return_value=response), \
             mock.patch.object(seat, "_stop_owned", return_value=True) as stop, \
             mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(seat.cmd_run(Args()), 0)
            start.assert_called_once()
            stop.assert_called_once()
            logged = json.loads((Path(temp) / "log.jsonl").read_text())
            self.assertEqual(logged["status"], "passed")
            self.assertNotIn("prompt", logged)
            self.assertIn("prompt_sha256", logged)

    def test_cleanup_failure_is_logged_without_prompt(self):
        response = '{"version":1,"kind":"review","verdict":"pass","findings":[]}'
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(seat, "LOG", Path(temp) / "log.jsonl"), \
             mock.patch.object(seat, "_session_status", return_value=(True, "clean")), \
             mock.patch.object(seat, "_start"), \
             mock.patch.object(seat, "_direct", return_value=response), \
             mock.patch.object(seat, "_stop_owned", return_value=False), \
             mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(seat.cmd_run(Args()), 1)
            logged = json.loads((Path(temp) / "log.jsonl").read_text())
            self.assertEqual(logged["status"], "cleanup_failed")
            self.assertNotIn("review", json.dumps(logged))

    def test_unsafe_model_is_rejected_before_lifecycle(self):
        args = Args()
        args.model = "safe; touch /tmp/nope"
        with mock.patch.object(seat, "_start") as start, mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(seat.cmd_run(args), 1)
            start.assert_not_called()

    def test_model_and_timeout_failures_keep_typed_status(self):
        for failure in (seat.SeatError("timed_out", "late"), seat.SeatError("contract_failed", "bad")):
            with self.subTest(status=failure.status), tempfile.TemporaryDirectory() as temp, \
                 mock.patch.object(seat, "LOG", Path(temp) / "log.jsonl"), \
                 mock.patch.object(seat, "_session_status", return_value=(True, "clean")), \
                 mock.patch.object(seat, "_start"), \
                 mock.patch.object(seat, "_direct", side_effect=failure), \
                 mock.patch.object(seat, "_stop_owned", return_value=True), \
                 mock.patch("sys.stderr", new=io.StringIO()):
                self.assertEqual(seat.cmd_run(Args()), 1)
                self.assertEqual(json.loads((Path(temp) / "log.jsonl").read_text())["status"], failure.status)

    def test_start_timeout_is_typed(self):
        timeout = subprocess.TimeoutExpired(["llm-session"], 1)
        with mock.patch.object(seat, "_run", side_effect=timeout):
            with self.assertRaises(seat.SeatError) as caught:
                seat._start("gemma4:e2b-mlx", 123, 1, False, 1)
        self.assertEqual(caught.exception.status, "timed_out")

    def test_direct_requires_terminal_done(self):
        class Response:
            def __init__(self):
                self.lines = iter([b'{"response":"{\\"version\\":1,\\"kind\\":\\"review\\",\\"verdict\\":\\"pass\\",\\"findings\\":[]}","done":false}\n'])
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def readline(self, _limit): return next(self.lines, b"")
        with mock.patch.object(seat.urllib.request, "urlopen", return_value=Response()):
            with self.assertRaises(seat.SeatError) as caught:
                seat._direct("m", b"p", "review", 1, 2)
        self.assertEqual(caught.exception.status, "contract_failed")

    def test_cleanup_refuses_unowned_nonempty_baseline(self):
        with mock.patch.object(seat, "_session_status", return_value=(False, "runner")), \
             mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(seat.cmd_cleanup(Args()), 1)

    def test_timeout_values_are_validated_before_start(self):
        args = Args()
        args.first_event_timeout = -1
        with mock.patch.object(seat, "_start") as start, mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(seat.cmd_run(args), 1)
            start.assert_not_called()

    def test_raced_lease_keeps_blocked_status_and_never_stops_other_owner(self):
        args = Args()
        blocked = seat.SeatError("blocked_by_existing_runner", "raced")
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(seat, "LOG", Path(temp) / "log.jsonl"), \
             mock.patch.object(seat, "_session_status", side_effect=[(True, "clean"), (False, "other owner")]), \
             mock.patch.object(seat, "_start", side_effect=blocked), \
             mock.patch.object(seat, "_lease_owner", return_value=99999), \
             mock.patch.object(seat, "_stop_owned") as stop, \
             mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(seat.cmd_run(args), 73)
            stop.assert_not_called()
            self.assertEqual(json.loads((Path(temp) / "log.jsonl").read_text())["status"], "blocked_by_existing_runner")

    def _fake_loc(self, body: str):
        temp = tempfile.TemporaryDirectory()
        script = Path(temp.name) / "loc"
        script.write_text("#!/bin/sh\n" + body)
        script.chmod(0o755)
        return temp, script

    def test_claude_fast_buffered_result(self):
        envelope = '{"version":1,"kind":"review","verdict":"pass","findings":[]}'
        event = json.dumps({"type": "result", "result": envelope})
        temp, script = self._fake_loc(f"printf '%s\\n' '{event}'\n")
        try:
            with mock.patch.dict("os.environ", {"HANDOFF_LOC_COMMAND": str(script)}):
                self.assertEqual(seat._claude("m", b"p", 2.0, 5.0), envelope)
        finally:
            temp.cleanup()

    def test_claude_first_event_no_progress_and_total_timeouts(self):
        cases = [
            ("sleep 2\n", "first-event", .15, .5),
            ("printf '{'; sleep 2\n", "partial-line", .15, .3),
            ("printf '%s\\n' '{\"type\":\"assistant\"}'; sleep 2\n", "no-progress", .25, .8),
            ("i=0; while [ $i -lt 20 ]; do printf '%s\\n' '{\"type\":\"assistant\"}'; i=$((i+1)); sleep .03; done\n", "total", .5, .2),
        ]
        for body, label, first, total_timeout in cases:
            with self.subTest(label=label):
                temp, script = self._fake_loc(body)
                try:
                    started = time.monotonic()
                    with mock.patch.dict("os.environ", {"HANDOFF_LOC_COMMAND": str(script)}):
                        with self.assertRaises(seat.SeatError) as caught:
                            seat._claude("m", b"p", first, total_timeout)
                    elapsed = time.monotonic() - started
                    self.assertEqual(caught.exception.status, "timed_out")
                    if label in {"first-event", "partial-line"}:
                        self.assertIn("first-event", caught.exception.detail)
                    elif label == "no-progress":
                        self.assertIn("no-progress", caught.exception.detail)
                    else:
                        self.assertIn("total", caught.exception.detail)
                    self.assertLess(elapsed, total_timeout + .25)
                finally:
                    temp.cleanup()

    def test_direct_connect_uses_remaining_total_deadline(self):
        captured = {}
        def fail(_request, timeout):
            captured["timeout"] = timeout
            raise TimeoutError()
        with mock.patch.object(seat.urllib.request, "urlopen", side_effect=fail):
            with self.assertRaises(seat.SeatError):
                seat._direct("m", b"p", "review", 10, .05)
        self.assertLessEqual(captured["timeout"], .05)


if __name__ == "__main__":
    unittest.main()
