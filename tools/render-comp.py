#!/usr/bin/env python3
"""Render one self-contained composition at desktop and mobile sizes."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import functools
import http.server
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request

RENDER_TIMEOUT = 30.0
CSP = ("default-src 'self' data: blob:; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'none'; frame-src 'none'; "
       "object-src 'none'; base-uri 'none'; form-action 'none'; "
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
        render(chrome, page, args.desktop.resolve(), 1440, 960)
        render(chrome, page, args.mobile.resolve(), 390, 844)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
