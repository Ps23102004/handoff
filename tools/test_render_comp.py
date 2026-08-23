#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock
import urllib.request
import urllib.error
import sys
import os
import socket
import struct
import http.server
import threading
import time
import json

PATH = Path(__file__).with_name("render-comp.py")
SPEC = importlib.util.spec_from_file_location("render_comp", PATH)
render_comp = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(render_comp)


class RenderTests(unittest.TestCase):
    @staticmethod
    def _server_frame(opcode, payload, *, fin=True):
        first = (0x80 if fin else 0) | opcode
        if len(payload) < 126:
            return bytes((first, len(payload))) + payload
        return bytes((first, 126)) + struct.pack("!H", len(payload)) + payload

    def test_devtools_reassembles_fragments_and_answers_ping(self):
        client, server = socket.socketpair()
        ws = render_comp.DevToolsSocket.__new__(render_comp.DevToolsSocket)
        ws.sock, ws.buffer, ws.next_id, ws.events = client, b"", 1, []
        result = b'{"id":1,"result":{"ok":true}}'
        server.sendall(
            self._server_frame(1, result[:8], fin=False)
            + self._server_frame(9, b"alive")
            + self._server_frame(0, result[8:])
        )
        try:
            self.assertEqual(ws._recv(), {"id": 1, "result": {"ok": True}})
            pong = server.recv(64)
            self.assertEqual(pong[0] & 0x0F, 10)
            length = pong[1] & 0x7F
            mask = pong[2:6]
            payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(pong[6:6 + length]))
            self.assertEqual(payload, b"alive")
        finally:
            client.close()
            server.close()

    def test_devtools_rejects_unverified_handshake(self):
        fake = mock.Mock()
        fake.recv.return_value = (
            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            b"Connection: Upgrade\r\nSec-WebSocket-Accept: wrong\r\n\r\n"
        )
        with mock.patch.object(render_comp.socket, "create_connection", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "handshake failed"):
                render_comp.DevToolsSocket("ws://127.0.0.1:1234/devtools/page/1")

    def test_local_server_is_loopback_and_serves_then_closes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "x.html").write_text("hello")
            with render_comp.local_server(root) as base:
                self.assertTrue(base.startswith("http://127.0.0.1:"))
                response = urllib.request.urlopen(base + "/x.html")
                self.assertEqual(response.read(), b"hello")
                self.assertEqual(response.headers["Content-Security-Policy"], render_comp.CSP)
                self.assertIn("sandbox", response.headers["Content-Security-Policy"])
                self.assertIn("form-action 'none'", response.headers["Content-Security-Policy"])
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(base + "/x.html", timeout=.2)

    def test_render_passes_exact_viewport_and_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake = root / "chrome"
            fake.write_text("#!/bin/sh\nfor a in \"$@\"; do case \"$a\" in --screenshot=*) p=${a#*=}; printf png > \"$p\";; esac; done\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            output = root / "screen.png"
            render_comp.render(str(fake), "http://127.0.0.1:1/x", output, 390, 844)
            self.assertEqual(output.read_bytes(), b"png")

    def test_failed_chrome_does_not_claim_output(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(RuntimeError):
                render_comp.render("/usr/bin/false", "http://127.0.0.1/x", Path(temp) / "x.png", 10, 10)

    def test_binary_override(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "chrome"
            binary.write_text("x")
            with mock.patch.dict("os.environ", {"HANDOFF_CHROME": str(binary)}):
                self.assertEqual(render_comp.chrome_binary(), str(binary))

    def test_stale_output_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "old.png"
            output.write_bytes(b"old")
            with self.assertRaises(RuntimeError):
                render_comp.render("/usr/bin/true", "http://127.0.0.1/x", output, 10, 10)
            self.assertEqual(output.read_bytes(), b"old")

    def test_full_main_renders_both_outputs_and_quotes_space(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            html = root / "with space.html"
            html.write_text("ok")
            fake = root / "chrome"
            fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" >> \"$HANDOFF_CHROME_ARGS\"\nfor a in \"$@\"; do case \"$a\" in --screenshot=*) p=${a#*=}; printf png > \"$p\";; esac; done\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            desktop, mobile = root / "desktop.png", root / "mobile.png"
            args_log = root / "args.txt"
            argv = ["render-comp.py", str(html), "--desktop", str(desktop), "--mobile", str(mobile)]
            with mock.patch.object(sys, "argv", argv), mock.patch.dict("os.environ", {"HANDOFF_CHROME": str(fake), "HANDOFF_CHROME_ARGS": str(args_log)}):
                self.assertEqual(render_comp.main(), 0)
            self.assertEqual(desktop.read_bytes(), b"png")
            self.assertEqual(mobile.read_bytes(), b"png")
            called = args_log.read_text()
            self.assertIn("--window-size=1440,960", called)
            self.assertIn("--window-size=390,844", called)
            self.assertIn("with%20space.html", called)

    def test_readiness_timeout_closes_owned_server(self):
        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(render_comp.urllib.request, "urlopen", side_effect=urllib.error.URLError("no")), \
             mock.patch.object(render_comp.time, "monotonic", side_effect=[0, 4]), \
             mock.patch.object(render_comp.time, "sleep"):
            with self.assertRaises(RuntimeError):
                with render_comp.local_server(Path(temp)):
                    pass

    def test_renderer_timeout_terminates_owned_process_group(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake = root / "chrome"
            pidfile = root / "pid"
            fake.write_text("#!/bin/sh\ntrap '' TERM\necho $$ > \"$HANDOFF_CHROME_PID\"\nsleep 60\n")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            with mock.patch.object(render_comp, "RENDER_TIMEOUT", .5), \
                 mock.patch.dict("os.environ", {"HANDOFF_CHROME_PID": str(pidfile)}):
                with self.assertRaises(RuntimeError):
                    render_comp.render(str(fake), "http://127.0.0.1/x", root / "x.png", 10, 10)
            pid = int(pidfile.read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def test_csp_blocks_top_level_navigation_to_second_origin(self):
        try:
            chrome = render_comp.chrome_binary()
        except RuntimeError:
            self.skipTest("local Chrome is not installed")
        hits = []
        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(204)
                self.end_headers()
            def log_message(self, *_args): pass
        target = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Target)
        thread = threading.Thread(target=target.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                destination = f"http://127.0.0.1:{target.server_port}/escaped"
                (root / "nav.html").write_text(f"<script>location.href={json.dumps(destination)}</script><h1>safe</h1>")
                with render_comp.local_server(root) as base:
                    # A blocked navigation may prevent Chrome's screenshot
                    # completion signal; either result is fine, but no request
                    # may reach the second origin.
                    with mock.patch.object(render_comp, "RENDER_TIMEOUT", 1):
                        try:
                            render_comp.render(chrome, base + "/nav.html", root / "shot.png", 390, 844)
                        except RuntimeError:
                            pass
                time.sleep(.2)
            self.assertEqual(hits, [])
        finally:
            target.shutdown()
            target.server_close()
            thread.join(timeout=2)

    def test_exact_renderer_navigates_source_once(self):
        if os.environ.get("HANDOFF_CHROME"):
            self.skipTest("exact CDP path is disabled by the fake seam")
        try:
            chrome = render_comp.chrome_binary()
        except RuntimeError:
            self.skipTest("local Chrome is not installed")
        hits = []
        class Study(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Security-Policy", render_comp.CSP)
                self.end_headers()
                self.wfile.write(
                    b'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
                    b"<title>study</title><h1>study</h1>"
                )
            def log_message(self, *_args): pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Study)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                url = f"http://127.0.0.1:{server.server_port}/study.html"
                render_comp.render_exact(chrome, url, Path(temp) / "shot.png", 390, 844)
            self.assertEqual(hits.count("/study.html"), 1, hits)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
