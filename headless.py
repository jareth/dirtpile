"""A headless Edge or Chrome, driven over the DevTools protocol with the standard library
(a minimal WebSocket client below), and a local server for the site to point it at.
Used by the render tests (tests/render.py) and to draw the link-preview images
(cards.py, tools/share_card.py).

The browser is Microsoft Edge (part of Windows) or Chrome. Set DIRTPILE_BROWSER to use
another Chromium-based browser.
"""
import base64
import contextlib
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import serve
from common import Abort

class DevTools:
    """A minimal WebSocket client for the Chrome DevTools protocol (text frames only)."""

    def __init__(self, ws_url):
        host, _, path = ws_url[len("ws://"):].partition("/")
        h, _, p = host.partition(":")
        self.sock = socket.create_connection((h, int(p)), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           f"Sec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("DevTools closed the connection")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(head.decode(errors="replace"))
        self.buf = head.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0
        self.events = []

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("DevTools closed the connection")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send(self, text):
        data = text.encode()
        head = bytes([0x81])
        n = len(data)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 1 << 16:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self):
        parts = []
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            op = b0 & 0x0F
            if op == 8:
                raise ConnectionError("DevTools closed the connection")
            if op in (0, 1):
                parts.append(payload)
                if b0 & 0x80:
                    return json.loads(b"".join(parts))

    def call(self, method, **params):
        self.next_id += 1
        my_id = self.next_id
        self._send(json.dumps({"id": my_id, "method": method, "params": params}))
        while True:
            msg = self._recv()
            if msg.get("id") == my_id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)

    def pump(self, seconds):
        """Collect events for a while (no command pending)."""
        self.sock.settimeout(seconds)
        try:
            while True:
                self.events.append(self._recv())
        except (socket.timeout, TimeoutError):
            pass
        finally:
            self.sock.settimeout(60)

    def js(self, expression, await_promise=False):
        r = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=await_promise)
        if "exceptionDetails" in r:
            raise RuntimeError(f"{expression[:60]}: {r['exceptionDetails'].get('text')} "
                               f"{(r['exceptionDetails'].get('exception') or {}).get('description', '')}")
        return r["result"].get("value")


def find_browser():
    candidates = [os.environ.get("DIRTPILE_BROWSER"),
                  r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  shutil.which("msedge"), shutil.which("google-chrome"), shutil.which("chromium"),
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    raise Abort("No Edge or Chrome found; set DIRTPILE_BROWSER to a Chromium-based browser.")


@contextlib.contextmanager
def browser(extra_args=()):
    profile = tempfile.mkdtemp(prefix="dirtpile-render-")
    proc = subprocess.Popen([find_browser(), "--headless=new", "--remote-debugging-port=0",
                             f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                             "--disable-extensions", "--disable-sync", "--hide-scrollbars", "--mute-audio",
                             "--force-color-profile=srgb", "--disable-background-networking",
                             "--disable-features=Translate,msEdgeSidebarV2,msUndersideButton",
                             *extra_args, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = Path(profile) / "DevToolsActivePort"
        for _ in range(200):
            try:
                if port_file.read_text().strip():
                    break
            except OSError:  # not there yet, or (Windows) still being written
                pass
            time.sleep(0.1)
        else:
            raise Abort("The browser didn't start its DevTools server.")
        port = open(port_file).read().split()[0]
        for _ in range(50):
            pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list"))
            pages = [p for p in pages if p.get("type") == "page"]
            if pages:
                break
            time.sleep(0.1)
        dt = DevTools(pages[0]["webSocketDebuggerUrl"])
        yield dt
    finally:
        proc.kill()
        proc.wait()
        shutil.rmtree(profile, ignore_errors=True)


# ---------------------------------------------------------------- site server

class Server(http.server.ThreadingHTTPServer):
    # The standard queue holds 5 waiting connections; several pages loading at once (the
    # share cards draw in 6 browsers) overflow it, and the extra connections are dropped.
    request_queue_size = 128


@contextlib.contextmanager
def site_server(data_dir):
    """serve.py's handler, with the data folder pointed at data_dir/ (holding build/)."""
    old = serve.DATA
    serve.DATA = Path(data_dir)

    class Quiet(serve.Handler):
        def log_message(self, *a):
            pass

    server = Server(("127.0.0.1", 0),
                                             lambda *a, **k: Quiet(*a, directory=serve.SITE, **k))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        serve.DATA = old


def wait_for(dt, condition, timeout=45):
    """Wait until `condition` (JS) is true and the network has been idle for a moment."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        dt.pump(0.25)
        if not inflight(dt) and dt.js(f"!!({condition})"):
            dt.js("document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => "
                  "requestAnimationFrame(r))))", await_promise=True)
            dt.pump(0.2)
            if not inflight(dt):
                return True
    return False


def inflight(dt):
    pending = set()
    for e in dt.events:
        m, p = e.get("method"), e.get("params", {})
        if m == "Network.requestWillBeSent":
            pending.add(p["requestId"])
        elif m in ("Network.loadingFinished", "Network.loadingFailed"):
            pending.discard(p["requestId"])
    return len(pending)
