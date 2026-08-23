#!/usr/bin/env python3
"""Render one self-contained composition at desktop and mobile sizes."""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import functools
import hashlib
import http.server
import os
from pathlib import Path
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import json

RENDER_TIMEOUT = 30.0
MAX_WS_MESSAGE = 64 * 1024 * 1024
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
CSP = ("default-src 'self' data: blob:; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'none'; frame-src 'none'; "
       "object-src 'none'; base-uri 'none'; form-action 'none'; "
       "navigate-to 'self'; "
       "sandbox allow-scripts allow-same-origin allow-modals")


class RenderHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def chrome_binary() -> str:
    override = os.environ.get("HANDOFF_CHROME")
    candidates = [override, shutil.which("google-chrome"), shutil.which("chromium"),
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise RuntimeError("Chrome/Chromium not found; set HANDOFF_CHROME")


@contextmanager
def local_server(directory: Path):
    handler = functools.partial(RenderHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        deadline = time.monotonic() + 3
        while True:
            try:
                with urllib.request.urlopen(url, timeout=.25):
                    break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("render server did not become ready")
                time.sleep(.05)
        yield url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def render(chrome: str, url: str, output: Path, width: int, height: int) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="handoff-render-") as temp:
        profile = Path(temp) / "profile"
        staged = Path(temp) / "screenshot.png"
        command = [
            chrome, "--headless", "--disable-gpu", "--hide-scrollbars",
            "--no-first-run", "--no-default-browser-check", "--disable-extensions",
            "--disable-background-networking", "--disable-component-update",
            "--disable-sync", f"--user-data-dir={profile}",
            "--host-resolver-rules=MAP * 0.0.0.0, EXCLUDE 127.0.0.1",
            "--run-all-compositor-stages-before-draw", "--virtual-time-budget=1500",
            f"--window-size={width},{height}", f"--screenshot={staged}", url,
        ]
        process = subprocess.Popen(
            command, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        rendered = False
        last_size = -1
        stable_samples = 0
        deadline = time.monotonic() + RENDER_TIMEOUT
        try:
            while time.monotonic() < deadline:
                if staged.is_file() and staged.stat().st_size > 0:
                    size = staged.stat().st_size
                    stable_samples = stable_samples + 1 if size == last_size else 0
                    last_size = size
                    if stable_samples >= 2:
                        rendered = True
                        break
                if process.poll() is not None:
                    rendered = staged.is_file() and staged.stat().st_size > 0
                    break
                time.sleep(.05)
        finally:
            if process.poll() is not None:
                pass
            else:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    # This process group was created above solely for the disposable
                    # renderer. It never contains Ollama or user-owned processes.
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
        if not rendered:
            raise RuntimeError("Chrome render timed out or exited without a screenshot")
        if not staged.is_file() or staged.stat().st_size == 0:
            raise RuntimeError("Chrome render produced an empty screenshot")
        os.replace(staged, output)


class DevToolsSocket:
    def __init__(self, url: str):
        parsed = urllib.parse.urlsplit(url)
        self.sock = socket.create_connection((parsed.hostname, parsed.port), timeout=5)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (f"GET {parsed.path} HTTP/1.1\r\nHost: {parsed.netloc}\r\n"
                   f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(request.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            part = self.sock.recv(4096)
            if not part:
                raise RuntimeError("Chrome DevTools websocket handshake ended early")
            response += part
            if len(response) > 65536:
                raise RuntimeError("Chrome DevTools websocket handshake was too large")
        header, self.buffer = response.split(b"\r\n\r\n", 1)
        lines = header.decode("latin-1").split("\r\n")
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        if b" 101 " not in lines[0].encode() or headers.get("sec-websocket-accept") != expected:
            raise RuntimeError("Chrome DevTools websocket handshake failed")
        if headers.get("upgrade", "").lower() != "websocket" or \
                "upgrade" not in headers.get("connection", "").lower():
            raise RuntimeError("Chrome DevTools websocket handshake headers were invalid")
        self.next_id = 1
        self.events = []

    def close(self): self.sock.close()

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        length = len(payload)
        head = bytearray([0x80 | opcode])
        if length < 126: head.append(0x80 | length)
        elif length < 65536: head.extend([0xFE]); head.extend(struct.pack("!H", length))
        else: head.extend([0xFF]); head.extend(struct.pack("!Q", length))
        head.extend(mask)
        head.extend(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self.sock.sendall(head)

    def _send(self, payload: bytes) -> None:
        self._send_frame(1, payload)

    def _exact(self, count: int) -> bytes:
        data = self.buffer[:count]
        self.buffer = self.buffer[count:]
        while len(data) < count:
            part = self.sock.recv(count - len(data))
            if not part:
                raise RuntimeError("Chrome DevTools socket closed")
            data += part
        return data

    def _recv(self) -> dict:
        fragments = bytearray()
        message_opcode = None
        while True:
            first, second = self._exact(2)
            fin, opcode, length = bool(first & 0x80), first & 0x0F, second & 0x7F
            if first & 0x70:
                raise RuntimeError("Chrome DevTools sent unsupported websocket extensions")
            if length == 126:
                length = struct.unpack("!H", self._exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._exact(8))[0]
            if length > MAX_WS_MESSAGE or len(fragments) + length > MAX_WS_MESSAGE:
                raise RuntimeError("Chrome DevTools websocket message was too large")
            mask = self._exact(4) if second & 0x80 else None
            data = self._exact(length)
            if mask:
                data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
            if opcode >= 8:
                if not fin or length > 125:
                    raise RuntimeError("Chrome DevTools sent an invalid control frame")
                if opcode == 8:
                    raise RuntimeError("Chrome DevTools closed")
                if opcode == 9:
                    self._send_frame(10, data)
                continue
            if opcode in (1, 2):
                if message_opcode is not None:
                    raise RuntimeError("Chrome DevTools started an overlapping message")
                message_opcode = opcode
            elif opcode != 0 or message_opcode is None:
                raise RuntimeError("Chrome DevTools sent an invalid continuation frame")
            fragments.extend(data)
            if fin:
                if message_opcode != 1:
                    raise RuntimeError("Chrome DevTools sent a non-text message")
                try:
                    return json.loads(fragments.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise RuntimeError("Chrome DevTools sent invalid JSON") from error

    def call(self, method: str, params: dict | None = None) -> dict:
        ident = self.next_id; self.next_id += 1
        self._send(json.dumps({"id": ident, "method": method, "params": params or {}}).encode())
        while True:
            message = self._recv()
            if message.get("id") == ident:
                if "error" in message: raise RuntimeError(f"Chrome DevTools error: {message['error']}")
                return message.get("result", {})
            if "method" in message:
                self.events.append(message)

    def wait_event(self, method: str, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        previous_timeout = self.sock.gettimeout()
        try:
            while True:
                for index, event in enumerate(self.events):
                    if event.get("method") == method:
                        return self.events.pop(index)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError(f"Chrome DevTools event timed out: {method}")
                self.sock.settimeout(min(remaining, 1.0))
                try:
                    message = self._recv()
                except socket.timeout:
                    continue
                if message.get("method") == method:
                    return message
                if "method" in message:
                    self.events.append(message)
        finally:
            self.sock.settimeout(previous_timeout)


def render_exact(chrome: str, url: str, output: Path, width: int, height: int) -> None:
    """Capture with CDP device emulation, avoiding macOS Chrome's 500px clamp."""
    if os.environ.get("HANDOFF_CHROME"):
        return render(chrome, url, output, width, height)  # hermetic fake seam
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="handoff-cdp-") as temp:
        profile = Path(temp) / "profile"
        command = [chrome, "--headless", "--disable-gpu", "--hide-scrollbars",
                   "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                   "--disable-background-networking", "--disable-component-update", "--disable-sync",
                   f"--user-data-dir={profile}", "--remote-debugging-port=0",
                   "--host-resolver-rules=MAP * 0.0.0.0, EXCLUDE 127.0.0.1", "about:blank"]
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
        ws = None
        try:
            active = profile / "DevToolsActivePort"
            deadline = time.monotonic() + 10
            while not active.is_file() and time.monotonic() < deadline:
                if process.poll() is not None: raise RuntimeError("Chrome exited before DevTools was ready")
                time.sleep(.05)
            if not active.is_file(): raise RuntimeError("Chrome DevTools did not become ready")
            port = int(active.read_text().splitlines()[0])
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/json/new?about%3Ablank", method="PUT")
            with urllib.request.urlopen(req, timeout=3) as response:
                target = json.load(response)
            ws = DevToolsSocket(target["webSocketDebuggerUrl"])
            ws.call("Page.enable")
            ws.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height,
                    "deviceScaleFactor": 1, "mobile": width <= 500, "screenWidth": width,
                    "screenHeight": height})
            ws.call("Page.navigate", {"url": url})
            ws.wait_event("Page.loadEventFired", 10)
            ws.call("Runtime.evaluate", {"expression": "document.fonts.ready", "awaitPromise": True,
                                          "returnByValue": True})
            metrics = ws.call("Runtime.evaluate", {"expression": "({w:innerWidth,h:innerHeight})",
                                                     "returnByValue": True})
            viewport = metrics["result"]["value"]
            if viewport != {"w": width, "h": height}:
                raise RuntimeError(f"Chrome viewport mismatch: {viewport}")
            shot = ws.call("Page.captureScreenshot", {"format": "png", "fromSurface": True,
                                                       "captureBeyondViewport": False})
            staged = Path(temp) / "shot.png"
            staged.write_bytes(base64.b64decode(shot["data"], validate=True))
            if not staged.stat().st_size: raise RuntimeError("Chrome returned an empty screenshot")
            os.replace(staged, output)
        finally:
            if ws: ws.close()
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try: process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL); process.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", type=Path)
    parser.add_argument("--desktop", type=Path, required=True)
    parser.add_argument("--mobile", type=Path, required=True)
    args = parser.parse_args()
    source = args.html.resolve()
    if not source.is_file() or source.suffix.lower() != ".html":
        parser.error("HTML composition does not exist")
    chrome = chrome_binary()
    with local_server(source.parent) as base:
        page = f"{base}/{urllib.parse.quote(source.name)}"
        render_exact(chrome, page, args.desktop.resolve(), 1440, 960)
        render_exact(chrome, page, args.mobile.resolve(), 390, 844)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
