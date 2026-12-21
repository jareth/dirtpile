"""Render tests for the Topsoil site: every main screen, at desktop and mobile sizes, in
light and dark mode, screenshotted and compared with approved baselines.

    py tests/render.py                 render, check and compare with tests/render/baseline/
    py tests/render.py --update        accept this run's screenshots as the new baselines
    py tests/render.py --only artist   only screens whose name contains "artist"
    py tests/render.py --real          the real build (data/build) instead: checks only, no
                                       baselines (the data changes with every crawl)
    py tests/render.py --coverage      also record which parts of site/js/ ran, in
                                       tests/render/output/js-coverage.html

Each screen is also checked, whatever the baseline says:
  - no JavaScript errors, failed requests or console errors
  - nothing wider than the viewport (no sideways scrolling)
  - the page background is the right colour for light or dark mode
  - the screen's own content is there (a heading, results, the suggestion list...)
and once per run, site/js shardOf agrees with build.py shard_of, and values from the
URL (query and artist path) are shown as text, never injected as markup.

The pages are the real site/ files served by serve.py's handler, with data built from the
invented dataset in tests/fixtures.py at a fixed time, so screenshots only change when
the site, build.py or the fixtures change. Fonts are self-hosted (site/fonts/), as on
the live site, so the tests run offline.

The browser is Microsoft Edge (part of Windows) or Chrome, headless, driven over the
DevTools protocol with the standard library (a minimal WebSocket client below). Set
TOPSOIL_BROWSER to use another Chromium-based browser.

Output goes to tests/render/output/: each screenshot, a diff image for each mismatch
(changed pixels in red), and report.html to look through them side by side.
"""
import argparse
import base64
import contextlib
import html
import http.server
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import build  # noqa: E402
import serve  # noqa: E402
from tests import fixtures  # noqa: E402
from tests import site_logic  # noqa: E402

BASELINE = HERE / "render" / "baseline"
OUTPUT = HERE / "render" / "output"

VIEWPORTS = {"desktop": {"width": 1280, "height": 800, "mobile": False},
             "mobile": {"width": 390, "height": 844, "mobile": True}}
SCHEMES = {"light": "rgb(243, 243, 240)", "dark": "rgb(18, 17, 23)"}  # --bg in site/style.css

# name -> (path, JS that is true once the screen has drawn, optional JS action after load)
SCREENS = {
    "home": ("/", "document.querySelector('#view h1') && document.querySelector('#foot').textContent", None),
    "home-suggest": ("/", "!document.getElementById('suggest').hidden && "
                          "document.querySelectorAll('#suggest li').length >= 5", "type:s"),
    "explore": ("/explore", "document.querySelectorAll('.results > *').length >= 10", None),
    "explore-filtered": ("/explore?place=QLD&style=shoegaze,dream%20pop&mode=any",
                         "document.querySelectorAll('.results > *').length >= 1", None),
    "explore-empty": ("/explore?style=no-such-style", "document.querySelector('.results .empty')", None),
    "artist": ("/artist/moss-arcade", "document.querySelector('#view h1') && "
                                      "document.querySelector('#view h1').textContent.includes('Moss Arcade')", None),
    "artist-long": ("/artist/the-extraordinarily-long-named-collective", "document.querySelector('#view h1')", None),
    "terms": ("/terms", "document.querySelector('#view h1') && document.querySelector('#foot .links')", None),
    "artist-stub": ("/artist/unsaved-act", "document.querySelector('#view .empty') && "
                                           "document.querySelector('#view .empty').textContent.includes('Unsaved Act')",
                    None),
}

# Applied before each page loads: no transitions or caret blink, and no trail carried over
# from the screen before (the artist page shows the artists visited this session).
# A URL ending in #keep-storage keeps it, for the stored-trail check.
PAGE_SETUP = """
if (location.hash !== '#keep-storage') sessionStorage.clear();
addEventListener('DOMContentLoaded', () => {
  // A constructed sheet, not a <style> element: the site's CSP (hosting/.htaccess, sent by
  // serve.py) blocks inline <style>, and the tests run under that policy.
  const s = new CSSStyleSheet();
  s.replaceSync('*,*::before,*::after{transition:none!important;animation:none!important;caret-color:transparent!important}');
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, s];
});
"""

PIXEL_TOLERANCE = 40      # per colour channel, for anti-aliasing differences
MAX_CHANGED = 0.001       # share of pixels that may differ before a screenshot fails


# ---------------------------------------------------------------- site/js coverage

class JsCoverage:
    """Which parts of the site's modules (site/js/) the run executed: V8's block coverage
    over DevTools, collected before every page load (a load starts fresh scripts) and
    combined."""

    def __init__(self, dt):
        self.src = {}
        for path in sorted((ROOT / "site" / "js").glob("*.js"), key=str):
            name = path.name
            with open(path, encoding="utf-8", newline="") as f:
                self.src[name] = f.read()
            # V8 offsets count UTF-16 units; they match str indexes while the code has no
            # characters outside the BMP.
            assert all(ord(c) <= 0xFFFF for c in self.src[name]), f"{name} has characters outside the BMP"
        self.ran = dict.fromkeys(self.src, 0)  # bit i set: character i ran at least once
        self.loads = 0
        self.dt = dt
        self.call = dt.call
        self.call("Profiler.enable")
        self.call("Profiler.startPreciseCoverage", callCount=True, detailed=True)
        dt.call = self._call

    def _call(self, method, **params):
        if method == "Page.navigate":
            self.take()
        return self.call(method, **params)

    def take(self):
        for script in self.call("Profiler.takePreciseCoverage")["result"]:
            folder, _, name = urllib.parse.urlsplit(script["url"]).path.rpartition("/")
            if folder != "/js" or name not in self.src:
                continue
            self.loads += name == "main.js"
            n = len(self.src[name])
            # The innermost range covering a character gives its count: paint the
            # ranges largest first, so the smaller ones inside them win.
            ranges = sorted((r for fn in script["functions"] for r in fn["ranges"]),
                            key=lambda r: r["startOffset"] - r["endOffset"])
            arr = bytearray(n)
            for r in ranges:
                a, b = r["startOffset"], min(r["endOffset"], n)
                arr[a:b] = (b"\x01" if r["count"] else b"\x00") * (b - a)
            self.ran[name] |= int.from_bytes(arr, "little")

    def report(self):
        """Lines of code (not blank, not comments) that ran in full, the lines that
        didn't ("file:line"), and an HTML copy of the code with what never ran marked."""
        self.take()
        total, missed, sections = 0, [], []
        for name, src in self.src.items():
            ran = self.ran[name].to_bytes(len(src), "little") if src else b""
            lines, mine, pos = 0, [], 0
            for no, line in enumerate(src.split("\n"), 1):
                code = line.strip()
                if code and not code.startswith("//"):
                    lines += 1
                    if any(not ran[pos + i] for i, c in enumerate(line) if not c.isspace()):
                        mine.append(no)
                pos += len(line) + 1
            parts, i = [], 0
            while i < len(src):
                j = i
                while j < len(src) and ran[j] == ran[i]:
                    j += 1
                text = html.escape(src[i:j])
                parts.append(text if ran[i] else f"<mark>{text}</mark>")
                i = j
            total += lines
            missed += [f"{name}:{no}" for no in mine]
            sections.append(f"<h2>{name}: {lines - len(mine)} of {lines} lines"
                            f"{', not in full: ' + spans(mine) if mine else ''}</h2><pre>{''.join(parts)}</pre>")
        path = OUTPUT / "js-coverage.html"
        with open(path, "w", encoding="utf-8") as f:
            f.write("<!doctype html><meta charset=utf-8><title>site/js coverage</title><style>"
                    "body{font:13px/1.45 Consolas,monospace;margin:1em}h2{font-size:14px;margin:2em 0 .5em}"
                    "mark{background:#fbb}</style>"
                    f"<p>{total - len(missed)} of {total} lines of code ran in full, over {self.loads} page "
                    f"loads. Code that never ran is marked.</p>" + "".join(sections))
        return total, missed, path


def spans(numbers):
    """[1, 2, 3, 7] -> "1-3, 7"."""
    out, start = [], None
    for a, b in zip(numbers, numbers[1:] + [None], strict=True):
        start = start or a
        if b != a + 1:
            out.append(f"{start}" if start == a else f"{start}-{a}")
            start = None
    return ", ".join(out)


# ---------------------------------------------------------------- the page's modules

# In page expressions, `app.data`, `app.model`, `app.router` and `app.search` are the
# page's own modules: the same instances the page uses, so changes to their data show.
APP_MODULES = ("data", "model", "router", "search")
APP_IMPORT = ("const app = Object.fromEntries(await Promise.all(%s.map(async m => [m, await import("
              "new URL(m + '.js', document.querySelector('script[type=module]').src))])));" % json.dumps(APP_MODULES))
# The page has loaded home.json and started (main.js fills in the footer then).
APP_READY = "document.getElementById('foot').textContent !== ''"


def app_js(dt, expression):
    """The value of expression in the page, with `app` (above) in scope."""
    return dt.js(f"(async () => {{ {APP_IMPORT} return ({expression}); }})()", await_promise=True)


# ---------------------------------------------------------------- WebSocket + DevTools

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
    candidates = [os.environ.get("TOPSOIL_BROWSER"),
                  r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  shutil.which("msedge"), shutil.which("google-chrome"), shutil.which("chromium"),
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    sys.exit("No Edge or Chrome found; set TOPSOIL_BROWSER to a Chromium-based browser.")


@contextlib.contextmanager
def browser():
    profile = tempfile.mkdtemp(prefix="topsoil-render-")
    proc = subprocess.Popen([find_browser(), "--headless=new", "--remote-debugging-port=0",
                             f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                             "--disable-extensions", "--disable-sync", "--hide-scrollbars", "--mute-audio",
                             "--force-color-profile=srgb", "--disable-background-networking",
                             "--disable-features=Translate,msEdgeSidebarV2,msUndersideButton",
                             "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
            sys.exit("The browser didn't start its DevTools server.")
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

@contextlib.contextmanager
def site_server(data_dir):
    """serve.py's handler, with the data folder pointed at data_dir/ (holding build/)."""
    old = serve.DATA
    serve.DATA = Path(data_dir)

    class Quiet(serve.Handler):
        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                             lambda *a, **k: Quiet(*a, directory=serve.SITE, **k))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        serve.DATA = old


# ---------------------------------------------------------------- one screen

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


def problems_in_events(events):
    """Errors seen while a screen loaded. A request that failed and then succeeded on a
    retry is not one: the page retries dropped connections, which serve.py sometimes has."""
    urls, ok, failed, out = {}, set(), [], []
    for e in events:
        m, p = e.get("method"), e.get("params", {})
        if m == "Network.requestWillBeSent":
            urls[p["requestId"]] = p["request"]["url"]
        elif m == "Network.responseReceived":
            if p["response"]["status"] < 400:
                ok.add(p["response"]["url"])
            else:
                failed.append((p["response"]["url"], f"HTTP {p['response']['status']}: {p['response']['url']}"))
        elif m == "Network.loadingFailed" and not p.get("canceled"):
            url = urls.get(p["requestId"], "?")
            failed.append((url, f"request failed: {p.get('errorText')} {url}"))
        elif m == "Log.entryAdded" and p["entry"]["level"] == "error":
            failed.append((p["entry"].get("url"), f"browser error: {p['entry']['text']} {p['entry'].get('url', '')}".strip()))
        elif m == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            out.append(f"JS error: {(d.get('exception') or {}).get('description') or d.get('text')}")
        elif m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            out.append("console error: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p["args"]))
    out += [msg for url, msg in failed if url not in ok]
    return sorted(set(out))


def render_screen(dt, base, path, ready, action, viewport, scheme):
    vp = VIEWPORTS[viewport]
    dt.call("Emulation.setDeviceMetricsOverride", width=vp["width"], height=vp["height"],
            deviceScaleFactor=1, mobile=vp["mobile"])
    dt.call("Emulation.setTouchEmulationEnabled", enabled=vp["mobile"])
    dt.call("Emulation.setEmulatedMedia", media="screen",
            features=[{"name": "prefers-color-scheme", "value": scheme},
                      {"name": "prefers-reduced-motion", "value": "reduce"}])
    dt.events.clear()
    dt.call("Page.navigate", url=base + path)
    problems = []
    if action and action.startswith("type:"):
        if not wait_for(dt, "document.querySelector('#view h1') && document.getElementById('start')"):
            problems.append("page did not load")
        dt.js("document.getElementById('start').focus()")
        dt.call("Input.insertText", text=action[5:])
    if not wait_for(dt, ready):
        problems.append(f"screen did not finish drawing (waiting for: {ready})")
    layout = dt.js("""(() => {
        const vw = document.documentElement.clientWidth;
        const wide = [...document.querySelectorAll('body *')].filter(el => {
          const r = el.getBoundingClientRect(), s = getComputedStyle(el);
          return r.width && s.visibility !== 'hidden' && s.position !== 'fixed' && (r.right > vw + 1 || r.left < -1)
            && !el.closest('.visually-hidden');
        }).slice(0, 5).map(el => el.tagName.toLowerCase() + (el.className && typeof el.className === 'string'
            ? '.' + el.className.trim().split(/\\s+/).join('.') : '') + ` (${Math.round(el.getBoundingClientRect().right)}px)`);
        // Text that runs past its box (a long unbroken word) doesn't widen any element.
        const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let n; (n = walk.nextNode()) && wide.length < 5;) {
          const r = document.createRange(); r.selectNodeContents(n);
          const b = r.getBoundingClientRect(), p = n.parentElement;
          if (b.width && (b.right > vw + 1 || b.left < -1) && !p.closest('.visually-hidden'))
            wide.push(`text in ${p.tagName.toLowerCase()}${p.className ? '.' + p.className : ''} `
                      + `"${n.textContent.trim().slice(0, 40)}" (${Math.round(b.right)}px)`);
        }
        return {scrollWidth: document.documentElement.scrollWidth, vw,
                height: Math.ceil(document.documentElement.scrollHeight),
                bg: getComputedStyle(document.body).backgroundColor,
                rootBg: getComputedStyle(document.documentElement).backgroundColor, wide};
    })()""")
    if layout["scrollWidth"] > layout["vw"]:
        problems.append(f"page scrolls sideways: {layout['scrollWidth']}px wide in a {layout['vw']}px viewport; "
                        f"widest: {', '.join(layout['wide']) or '?'}")
    elif layout["wide"]:
        problems.append(f"content past the viewport edge (clipped): {', '.join(layout['wide'])}")
    bg = layout["bg"] if layout["bg"] != "rgba(0, 0, 0, 0)" else layout["rootBg"]
    if bg != SCHEMES[scheme]:
        problems.append(f"background is {bg}, expected {SCHEMES[scheme]} for {scheme} mode")
    problems += problems_in_events(dt.events)
    height = min(layout["height"], 12000)
    shot = dt.call("Page.captureScreenshot", format="png", captureBeyondViewport=True,
                   clip={"x": 0, "y": 0, "width": vp["width"], "height": height, "scale": 1})
    return base64.b64decode(shot["data"]), problems


# ---------------------------------------------------------------- comparing images

COMPARE_JS = """(async (a, b, tol) => {
  const load = src => new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = bad; i.src = src; });
  const [x, y] = await Promise.all([load(a), load(b)]);
  if (x.width !== y.width || x.height !== y.height)
    return {size: [x.width, x.height, y.width, y.height]};
  const c = document.createElement('canvas'); c.width = x.width; c.height = x.height;
  const g = c.getContext('2d');
  g.drawImage(x, 0, 0); const p = g.getImageData(0, 0, c.width, c.height);
  g.clearRect(0, 0, c.width, c.height);
  g.drawImage(y, 0, 0); const q = g.getImageData(0, 0, c.width, c.height);
  const out = g.createImageData(c.width, c.height);
  let changed = 0;
  for (let i = 0; i < p.data.length; i += 4) {
    const d = Math.max(Math.abs(p.data[i] - q.data[i]), Math.abs(p.data[i+1] - q.data[i+1]), Math.abs(p.data[i+2] - q.data[i+2]));
    const grey = (q.data[i] + q.data[i+1] + q.data[i+2]) / 3;
    if (d > tol) { changed++; out.data.set([255, 0, 0, 255], i); }
    else out.data.set([grey, grey, grey, 60], i);
  }
  g.putImageData(out, 0, 0);
  return {changed, total: p.data.length / 4, diff: changed ? c.toDataURL('image/png').split(',')[1] : null};
})"""


def compare(dt, baseline_png, actual_png):
    a = "data:image/png;base64," + base64.b64encode(baseline_png).decode()
    b = "data:image/png;base64," + base64.b64encode(actual_png).decode()
    return dt.js(f"{COMPARE_JS}({json.dumps(a)}, {json.dumps(b)}, {PIXEL_TOLERANCE})", await_promise=True)


# ---------------------------------------------------------------- report

def write_report(results, real):
    rows = []
    for r in results:
        status = "ok" if r["ok"] else "FAIL"
        imgs = []
        if not real and (BASELINE / (r["name"] + ".png")).exists():
            imgs.append(("baseline", f"../baseline/{r['name']}.png"))  # from OUTPUT
        imgs.append(("this run", r["name"] + ".png"))
        if r.get("diff"):
            imgs.append(("changed pixels", r["name"] + ".diff.png"))
        cells = "".join(f'<figure><figcaption>{c}</figcaption><a href="{html.escape(s)}">'
                        f'<img src="{html.escape(s)}" loading="lazy"></a></figure>' for c, s in imgs)
        notes = "".join(f"<li>{html.escape(n)}</li>" for n in r["notes"])
        rows.append(f'<section class="{status.lower()}"><h2>{status} · {html.escape(r["name"])}</h2>'
                    f'<ul>{notes}</ul><div class="imgs">{cells}</div></section>')
    page = ("<!DOCTYPE html><meta charset=utf-8><title>Topsoil render tests</title><style>"
            "body{font:14px system-ui;margin:2rem;background:#eee}section{background:#fff;padding:1rem;margin:0 0 1rem}"
            ".fail h2{color:#c00}.imgs{display:flex;gap:1rem;align-items:flex-start}figure{margin:0;flex:1;max-width:420px}"
            "img{width:100%;border:1px solid #ccc}</style>"
            f"<h1>Topsoil render tests{' (real data)' if real else ''}</h1>"
            f"<p>{sum(r['ok'] for r in results)} of {len(results)} screenshots passed.</p>" + "".join(rows))
    (OUTPUT / "report.html").write_text(page, encoding="utf-8")


# ---------------------------------------------------------------- main

XSS_ID = "xss-probe"
# Closes an attribute or a tag, then adds an element that flags itself when it runs.
XSS = f'"\'><img id="{XSS_ID}" src="x" onerror="window.__xss=1">'


def hostile_urls():
    """Explore and artist URLs with the injection string in every value the page reads.
    Each explore URL also sets a style, so the filter chips and Clear all link show."""
    q = urllib.parse.quote(XSS, safe="")
    urls = [f"/explore?style=pop&{k}={q}" for k in ("sort", "place", "mode", "recent", "inferred")]
    urls += [f"/explore?style={q}", f"/explore?style=pop,{q}&mode=any", f"/artist/{q}"]
    return urls


def parity_problems(dt):
    """freshness() and REASONS in site/js/model.js against freshness() and reason_text() in
    build.py, which pick the home page's fresh list and word build.py --show."""
    problems = []
    app_js(dt, "app.data.loadCore()")
    now = datetime.fromisoformat(app_js(dt, "app.data.site.home.builtAt"))
    rows = app_js(dt, "app.data.site.artists.map(a => [a, app.model.freshness(a)])")
    for a, js in rows:
        py = build.freshness(a, now)
        if abs(py - js) > 1e-9:
            problems.append(f"freshness of {a['slug']}: model.js {js:.6f}, build.py {py:.6f}")
    if not rows:
        problems.append("no artists loaded to compare freshness")
    for code in range(app_js(dt, "app.model.REASONS.length")):
        js = app_js(dt, f"app.model.REASONS[{code}]('ARG', 'This Act', 'Other Act')")
        py = build.reason_text(code, "ARG", "This Act", "Other Act")
        if js != py:
            problems.append(f"reason {code}: model.js {js!r}, build.py {py!r}")
    return problems[:8]


# Added to the loaded data in the page: an artist, a linked-only artist and a detail
# record with markup in every field the pages show (review: test gaps, escaping).
HOSTILE_SETUP = """(async () => {
  const { loadCore, site, detailShards, shardOf } = app.data;
  await loadCore();
  const H = %s;
  const a = { ...site.artists[0], slug: 'hostile-act', name: H + ' Name', region: H + 'Town', state: 'QLD',
    genres: [H + 'Genre'], tags: [H + 'tag', 'indie'], inferred: [{ term: H + 'inf', weight: 0.5, via: H + 'Via' }] };
  site.artists.push(a); site.bySlug.set(a.slug, a);
  site.home.stubs['hostile-stub'] = H + 'Stub';
  detailShards.set(shardOf('hostile-act'), Promise.resolve({ 'hostile-act': {
    summary: H + 'summary', soundsLike: [H + 'like'], links: { [H + 'site']: 'https://x.example/' + H },
    related: [[0, 50, [0], [2, H + 'reason']], ['hostile-stub', 40, [1]]] } }));
  return true;
})()""" % json.dumps(XSS + "\"&'")


def hostile_names(dt, base):
    """Markup in artist data shows as text on explore, artist and linked-only pages."""
    marker = XSS + "\"&'"
    probe = f"!!(window.__xss || document.getElementById({json.dumps(XSS_ID)}))"
    dt.call("Page.navigate", url=base + "/")
    wait_for(dt, APP_READY)
    app_js(dt, HOSTILE_SETUP)
    problems = []
    for path, shows in ((f"/explore?style={urllib.parse.quote(marker + 'tag')}", marker + " Name"),
                        ("/artist/hostile-act", marker + " Name"),
                        ("/artist/hostile-stub", marker + "Stub")):
        app_js(dt, f"app.router.go({json.dumps(path)})")  # in the page, so the added data stays
        if not wait_for(dt, f"document.querySelector('#view').textContent.includes({json.dumps(shows)})"):
            problems.append(f"{path}: the name didn't show as text")
        dt.pump(0.3)
        if dt.js(probe):
            problems.append(f"{path}: markup from the data was injected")
    return problems


KEYS = {"ArrowDown": 40, "ArrowUp": 38, "Enter": 13, "Escape": 27}


def press(dt, key):
    for kind in ("rawKeyDown", "keyUp"):
        dt.call("Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode=KEYS[key])
    dt.pump(0.1)


def type_into(dt, selector, text):
    dt.js(f"(e => {{ e.focus(); e.value = ''; }})(document.querySelector({json.dumps(selector)}))")
    dt.call("Input.insertText", text=text)
    dt.pump(0.1)


def controls(dt, base):
    """The controls on each page, used as a person would (review: test gaps, found by
    coverage): filter menus, style suggestions, the start box, state buttons, the
    related-artist filter, the info button, the trail and keeping the scroll position.
    Every filter is also reached by URL elsewhere; these check the controls set it."""
    problems = []

    def check(expr, what, timeout=10):
        if not wait_for(dt, expr, timeout=timeout):
            problems.append(what)
            return False
        return True

    def search():
        return dt.js("location.pathname + location.search")

    def explore(query):
        dt.call("Page.navigate", url=f"{base}/explore?{query}")
        return check("!!document.querySelector('#f-sort')", f"/explore?{query}: didn't render")

    def change(selector, value):
        dt.js(f"(e => {{ if (e.type === 'checkbox') e.checked = {json.dumps(value)}; else e.value = {json.dumps(value)};"
              f" e.dispatchEvent(new Event('change')); }})(document.querySelector({json.dumps(selector)}))")

    # Filter menus each set their URL value (and the default removes it).
    for selector, value, want, gone in (("#f-sort", "plays", "sort=plays", None),
                                        ("#f-sort", "fresh", None, "sort="),
                                        ("#f-mode", "any", "mode=any", None),
                                        ("#f-recent", "90", "recent=90", None),
                                        ("#f-inferred", False, "inferred=0", None)):
        if explore("style=indie"):
            change(selector, value)
            ok = (f"location.search.includes({json.dumps(want)})" if want
                  else f"!location.search.includes({json.dumps(gone)})")
            check(f"{ok} && !!document.querySelector('#f-sort')", f"{selector} = {value!r}: URL is {search()}")
    if explore("style=indie"):
        region = dt.js("[...document.querySelectorAll('#f-place option')].find(o => o.value && !o.value.match(/^[A-Z]{2,3}$/)).value")
        change("#f-place", region)
        check(f"new URLSearchParams(location.search).get('place') === {json.dumps(region)}",
              f"#f-place = {region!r}: URL is {search()}")

    # Chips: removing a style, clearing a filter behind More filters.
    if explore("style=indie,pop&recent=180"):
        dt.js("document.querySelector('[data-rm=\"indie\"]').click()")
        check("new URLSearchParams(location.search).get('style') === 'pop'", f"removing indie: URL is {search()}")
        dt.js("document.querySelector('[data-clear=\"recent\"]').click()")
        check("!location.search.includes('recent') && location.search.includes('style=pop')",
              f"clearing recent: URL is {search()}")

    # More filters stays open while filters change.
    if explore("style=indie"):
        dt.js("document.querySelector('.more-toggle').click()")
        check("!document.querySelector('#more').hidden", "More filters didn't open")
        change("#f-mode", "any")
        check("location.search.includes('mode=any') && !document.querySelector('#more').hidden",
              "More filters closed when a filter changed")
        dt.js("document.querySelector('.more-toggle').click()")
        check("document.querySelector('#more').hidden", "More filters didn't close")

    # Style suggestions: arrows move, Enter adds the highlighted style, Escape closes,
    # Enter with no suggestion adds the typed text, a click adds the clicked one.
    if explore("style=indie"):
        type_into(dt, "#f-style", "o")
        if check("!document.querySelector('#f-suggest').hidden", "style suggestions didn't show"):
            n = dt.js("document.querySelectorAll('#f-suggest li').length")
            press(dt, "ArrowDown")
            press(dt, "ArrowDown")
            press(dt, "ArrowUp")
            want = dt.js("document.querySelector('#f-suggest li.on span').textContent")
            if n > 1 and dt.js("document.querySelector('#f-suggest li.on').dataset.i") != "1":
                problems.append("arrow keys didn't move the style suggestion")
            press(dt, "Enter")
            check(f"new URLSearchParams(location.search).get('style') === {json.dumps('indie,' + want)}",
                  f"Enter on suggestion {want!r}: URL is {search()}")
    if explore("style=indie"):
        type_into(dt, "#f-style", "o")
        check("!document.querySelector('#f-suggest').hidden", "style suggestions didn't show again")
        press(dt, "Escape")
        check("document.querySelector('#f-suggest').hidden", "Escape didn't close the style suggestions")
        type_into(dt, "#f-style", "Zzqx Sound")
        press(dt, "Enter")
        check("new URLSearchParams(location.search).get('style') === 'indie,zzqx sound'",
              f"Enter on typed text: URL is {search()}")
    if explore("style=indie"):
        type_into(dt, "#f-style", "o")
        if check("document.querySelectorAll('#f-suggest li').length > 1", "too few style suggestions to click"):
            want = dt.js("document.querySelectorAll('#f-suggest li')[1].querySelector('span').textContent")
            dt.js("document.querySelectorAll('#f-suggest li')[1].dispatchEvent(new MouseEvent('mousedown', {bubbles: true}))")
            check(f"new URLSearchParams(location.search).get('style') === {json.dumps('indie,' + want)}",
                  f"clicking suggestion {want!r}: URL is {search()}")

    # Remembered scroll position, for Back.
    if explore(""):
        dt.js("scrollTo(0, 600)")
        check("scrollY > 0 && (history.state || {}).y === scrollY", "the scroll position wasn't saved", timeout=5)

    # Home: state buttons open and close the region list.
    dt.call("Page.navigate", url=base + "/")
    if check("!!document.querySelector('.state button')", "home: no state button with regions"):
        dt.js("document.querySelector('.state button').click()")
        check("!document.querySelector('#state-regions').hidden && document.querySelectorAll('#state-regions a').length > 1"
              " && document.querySelector('.state button').getAttribute('aria-expanded') === 'true'",
              "state button didn't open its regions")
        dt.js("document.querySelector('.state button').click()")
        check("document.querySelector('#state-regions').hidden", "state button didn't close its regions")

    # Start box: arrows, Enter, Escape and a click.
    for how in ("keys", "click"):
        dt.call("Page.navigate", url=base + "/")
        check("!!document.querySelector('.state')", "home didn't render")
        type_into(dt, "#start", "a")
        if not check("!document.querySelector('#suggest').hidden && document.querySelectorAll('#suggest li').length > 2",
                     "start box suggestions didn't show"):
            continue
        hashes = app_js(dt, "app.search.suggestions('a').map(e => e.href)")
        if how == "keys":
            press(dt, "ArrowDown")
            press(dt, "ArrowDown")
            press(dt, "ArrowUp")
            if dt.js("document.querySelector('#suggest li.on').id") != "start-opt-1":
                problems.append("arrow keys didn't move the start box suggestion")
            press(dt, "Enter")
        else:
            dt.js("document.querySelectorAll('#suggest li')[2].dispatchEvent(new MouseEvent('mousedown', {bubbles: true}))")
        want = hashes[1 if how == "keys" else 2]
        check(f"location.pathname + location.search === {json.dumps(want)} && document.querySelector('#start').value === ''",
              f"start box {how}: went to {search()}, expected {want}")
    dt.call("Page.navigate", url=base + "/")
    check("!!document.querySelector('.state')", "home didn't render")
    type_into(dt, "#start", "a")
    check("!document.querySelector('#suggest').hidden", "start box suggestions didn't show")
    # A real Escape also clears a search box (the browser's own default), which hides the
    # list anyway; a page event has no default, so only the page's handling can close it.
    dt.js("document.querySelector('#start').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
    check("document.querySelector('#suggest').hidden && document.querySelector('#start').value === 'a'"
          " && location.pathname === '/'", "Escape didn't close the start box")

    # Artist page: the info button, the related filter and the trail.
    app_js(dt, "app.data.loadCore()")
    slug = app_js(dt, "app.data.site.artists.find(a => a.inferred.length).slug")
    dt.call("Page.navigate", url=f"{base}/artist/{urllib.parse.quote(slug)}")
    if check("!!document.querySelector('#view .info')", f"/artist/{slug}: no info button"):
        dt.js("document.querySelector('#view .info').click()")
        check("!document.querySelector('#derived-info').hidden", "info button didn't open its panel")
        dt.js("document.querySelector('#view .info').click()")
        check("document.querySelector('#derived-info').hidden", "info button didn't close its panel")
    found = False
    for slug in app_js(dt, "app.data.site.artists.slice(0, 30).map(a => a.slug)"):
        dt.call("Page.navigate", url=f"{base}/artist/{urllib.parse.quote(slug)}")
        if wait_for(dt, "!!document.querySelector('#view h1')", timeout=10) and dt.js("!!document.querySelector('.rel-filter')"):
            found = True
            break
    if not found:
        problems.append("no artist in the first 30 has a related filter")
    else:
        g = dt.js("document.querySelector('.rel-filter button[data-g]:not([data-g=\"\"])').dataset.g")
        dt.js(f"document.querySelector('.rel-filter [data-g={json.dumps(g)}]').click()")
        shown = ("[...document.querySelectorAll('.related .item')].filter(t => !t.hidden)")
        check(f"{shown}.length > 0 && {shown}.every(t => t.dataset.groups.split(' ').includes({json.dumps(g)}))"
              f" && [...document.querySelectorAll('.related .item')].some(t => t.hidden)"
              f" && document.querySelector('.rel-filter [data-g={json.dumps(g)}]').getAttribute('aria-pressed') === 'true'",
              f"related filter {g!r} didn't narrow the list")
        dt.js("document.querySelector('.rel-filter [data-g=\"\"]').click()")
        check("![...document.querySelectorAll('.related .item')].some(t => t.hidden)", "related filter All didn't show all")
        name = dt.js("document.querySelector('#view h1').textContent")
        dt.js("document.querySelector('.related a.name[href^=\"/artist/\"]').click()")
        check(f"!!document.querySelector('.trail') && document.querySelector('.trail a').textContent === {json.dumps(name)}",
              "following a related artist didn't show the trail")
    return problems


def load_errors(dt, base):
    """When the data can't be loaded the page says so, rather than staying on Loading."""
    problems = []
    dt.call("Network.setCacheDisabled", cacheDisabled=True)
    app_js(dt, "app.data.loadCore()")
    slug = app_js(dt, "app.data.site.artists[0].slug")
    shard = app_js(dt, f"app.data.shardOf({json.dumps(slug)})")
    # Review Q6: a 4xx or a file that isn't JSON is asked for once; a lost connection is
    # tried again (3 times).
    dt.call("Page.navigate", url=base + "/")
    wait_for(dt, APP_READY)
    dt.call("Network.setBlockedURLs", urls=["*/dropped.json"])
    try:
        for url, tries in (("/data/build/no-such-file.json", 1), ("/js/main.js", 1), ("/data/build/dropped.json", 3)):
            dt.events.clear()
            got = app_js(dt, f"app.data.getJSON({json.dumps(url)}).then(() => 'loaded', e => e.message)")
            dt.pump(0.2)
            asked = sum(1 for e in dt.events if e.get("method") == "Network.requestWillBeSent"
                        and e["params"]["request"]["url"].endswith(url))
            if asked != tries or got == "loaded":
                problems.append(f"{url}: asked for {asked} times ({got!r}), expected {tries}")
    finally:
        dt.call("Network.setBlockedURLs", urls=[])
    for blocked, path in (("*/home.json", "/"), ("*/core.json", "/explore?style=indie"),
                          (f"*/details/{shard}.json", f"/artist/{urllib.parse.quote(slug)}")):
        dt.call("Network.setBlockedURLs", urls=[blocked])
        try:
            dt.call("Page.navigate", url=base + path)
            if not wait_for(dt, "document.querySelector('#view').textContent.includes(\"Couldn't load the data\")", timeout=15):
                problems.append(f"{path} with {blocked} blocked: shows "
                                f"{dt.js('document.querySelector(\"#view\").textContent.trim()')[:60]!r}")
        finally:
            dt.call("Network.setBlockedURLs", urls=[])
    return problems


def explore_logic(dt, base, data_dir):
    """Explore's filters, matching and sorts against tests/site_logic.py's model of them,
    then Show more and the list coming back after Back. Returns problems."""
    home, core = site_logic.load_build(data_dir)
    now = site_logic.parse(home["builtAt"])
    problems = []
    done = "document.querySelector('.results .item, .results .empty')"
    for query in site_logic.queries(core):
        want = site_logic.expected(core, now, query)
        dt.call("Page.navigate", url=f"{base}/explore?{query}")
        if not wait_for(dt, done):
            problems.append(f"?{query}: list didn't render")
            continue
        got = dt.js(site_logic.PAGE_RESULTS)
        if got["count"] != len(want):
            problems.append(f"?{query}: says {got['count']} artists, expected {len(want)}")
        if got["slugs"] != want[:site_logic.PAGE_SIZE]:
            first = next((i for i, (g, w) in enumerate(zip(got["slugs"], want, strict=False)) if g != w),
                         min(len(got["slugs"]), len(want)))
            problems.append(f"?{query}: list differs from item {first + 1} "
                            f"(page {got['slugs'][first:first + 2]}, expected {want[first:first + 2]})")
    fresh = [row[home["fresh"]["fields"].index("slug")] for row in home["fresh"]["rows"]]
    if fresh != site_logic.expected(core, now, "")[:len(fresh)]:
        problems.append(f"home's fresh list {fresh[:3]}... isn't the top of the unfiltered explore list")
    if not problems and len(core["rows"]) <= site_logic.PAGE_SIZE:
        problems.append("the test data has too few artists to check Show more")
    if problems:
        return problems

    # Show more adds the rest, and Back from an artist comes back to the longer list.
    want = site_logic.expected(core, now, "")
    dt.call("Page.navigate", url=f"{base}/explore")
    wait_for(dt, done)
    dt.js("document.querySelector('#show-more').click()")
    dt.pump(0.3)
    got = dt.js(site_logic.PAGE_RESULTS)["slugs"]
    if got != want[:2 * site_logic.PAGE_SIZE]:
        problems.append(f"Show more: {len(got)} listed, expected {min(len(want), 2 * site_logic.PAGE_SIZE)} in order")
    dt.js("document.querySelector('.results .item a.name').click()")
    if not wait_for(dt, "!!document.querySelector('#view h1') && location.pathname.startsWith('/artist/')"):
        problems.append("Show more: opening an artist from the list failed")
        return problems
    dt.js("history.back()")
    if not wait_for(dt, f"document.querySelectorAll('.results .item').length > {site_logic.PAGE_SIZE}"):
        problems.append("Back: the list came back without the artists Show more added")
    return problems


def real_screens():
    """The real build's screens: the fixture's artist pages become real artists."""
    home = json.loads((ROOT / "data" / "build" / "home.json").read_text(encoding="utf-8"))
    names = home["names"]
    longest = max(names, key=lambda n: len(n[1]))
    screens = dict(SCREENS)
    screens["artist"] = (f"/artist/{home['fresh']['rows'][0][0]}", "document.querySelector('#view h1')", None)
    screens["artist-long"] = (f"/artist/{longest[0]}", "document.querySelector('#view h1')", None)
    stub = next(iter(home["stubs"]), None)
    if stub:
        screens["artist-stub"] = (f"/artist/{stub}", "document.querySelector('#view .empty')", None)
    else:
        screens.pop("artist-stub")
    screens["explore-filtered"] = (f"/explore?place={home['regions'][0]['region']}",
                                   "document.querySelectorAll('.results > *').length >= 1", None)
    return screens


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", help="save this run's screenshots as the baselines")
    ap.add_argument("--only", help="only screens whose name contains this")
    ap.add_argument("--real", action="store_true", help="use the real build in data/build (checks only)")
    ap.add_argument("--coverage", action="store_true", help="record which parts of site/js/ ran")
    args = ap.parse_args()
    if args.real and args.update:
        sys.exit("--update applies to the fixture data only")

    if OUTPUT.is_dir():
        shutil.rmtree(OUTPUT)
    OUTPUT.mkdir(parents=True)
    BASELINE.mkdir(parents=True, exist_ok=True)

    with contextlib.ExitStack() as stack:
        if args.real:
            data_dir = ROOT / "data"
            screens = real_screens()
        else:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="topsoil-data-"))
            with contextlib.redirect_stdout(io.StringIO()):
                fixtures.build_site_data(tmp)
            data_dir = Path(tmp) / "data"
            screens = SCREENS
        base = stack.enter_context(site_server(data_dir))
        dt = stack.enter_context(browser())
        for domain in ("Page", "Runtime", "Network", "Log"):
            dt.call(f"{domain}.enable")
        dt.call("Network.setCacheDisabled", cacheDisabled=True)
        dt.call("Emulation.setFocusEmulationEnabled", enabled=True)  # focus works in a headless page
        dt.call("Page.addScriptToEvaluateOnNewDocument", source=PAGE_SETUP)
        coverage = JsCoverage(dt) if args.coverage else None

        jobs = [(f"{s}-{v}-{c}", s, v, c) for s in screens for v in VIEWPORTS for c in SCHEMES
                if not args.only or args.only in s]
        if not jobs:
            sys.exit(f"No screens match --only {args.only}: {', '.join(screens)}")
        results, shots = [], {}
        for name, screen, viewport, scheme in jobs:
            path, ready, action = screens[screen]
            png, notes = render_screen(dt, base, path, ready, action, viewport, scheme)
            shots[name] = png
            (OUTPUT / (name + ".png")).write_bytes(png)
            results.append({"name": name, "notes": notes, "ok": not notes})
            print(f"{'ok  ' if not notes else 'FAIL'} {name}" + "".join(f"\n       {n}" for n in notes), flush=True)

        # The shard hash must match between Python and JavaScript, or artist pages load
        # the wrong detail file.
        dt.call("Page.navigate", url=base + "/")
        wait_for(dt, APP_READY)
        slugs = ["moss-arcade", "a", "the-extraordinarily-long-named-collective", "reneé-x", "zz-top-99"]
        js = app_js(dt, f"{json.dumps(slugs)}.map(app.data.shardOf)")
        py = [build.shard_of(s) for s in slugs]
        shard_ok = js == py
        print(f"{'ok  ' if shard_ok else 'FAIL'} shardOf (data.js) matches shard_of (build.py)"
              + ("" if shard_ok else f": {js} vs {py}"))
        parity = parity_problems(dt)
        shard_ok = shard_ok and not parity
        print(f"{'ok  ' if not parity else 'FAIL'} freshness and reason wording match build.py"
              + "".join(f"\n       {e}" for e in parity))

        # Values from the URL must show as text, never become markup (review S1: sort= once
        # went into the Clear all link unescaped).
        escapes = []
        for path in hostile_urls():
            dt.call("Page.navigate", url=base + path)
            if not wait_for(dt, "document.querySelector('#view h1') || [...document.querySelectorAll('#view .empty')]"
                                ".some(e => !e.textContent.startsWith('Loading'))"):
                escapes.append(f"{path}: page didn't render")
                continue
            dt.pump(0.5)  # let an injected onerror handler run, if there is one
            if dt.js(f"!!(window.__xss || document.getElementById({json.dumps(XSS_ID)}))"):
                escapes.append(f"{path}: markup from the URL was injected")
        escape_ok = not escapes
        print(f"{'ok  ' if escape_ok else 'FAIL'} values from the URL are escaped"
              + "".join(f"\n       {e}" for e in escapes))

        # Review C9: odd URLs and stored values give a page, never a stuck or broken one.
        rendered = ("document.querySelector('#view h1') || [...document.querySelectorAll('#view .empty')]"
                    ".some(e => !e.textContent.startsWith('Loading'))")
        odd = []
        for path in ("/artist/%E0", "/artist/%", "/artist/constructor", "/artist/__proto__",
                     "/artist/toString", "/artist/hasOwnProperty"):
            dt.call("Page.navigate", url=base + path)
            if not wait_for(dt, rendered):
                odd.append(f"{path}: page stuck on loading")
            elif (text := dt.js("document.querySelector('#view').textContent.trim()")) != "Unknown artist.":
                odd.append(f"{path}: shows {text[:60]!r}")
        dt.call("Page.navigate", url=base + "/")
        wait_for(dt, "!!document.querySelector('#view a[href^=\"/artist/\"]')")
        artist_path = dt.js("document.querySelector('#view a[href^=\"/artist/\"]').getAttribute('href')")
        for stored in ("{not json", "null", "{}", '"moss-arcade"', "[1, null, {}]", "42"):
            dt.call("Page.navigate", url=base + "/")
            wait_for(dt, rendered)
            dt.js(f"sessionStorage.setItem('trail', {json.dumps(stored)})")
            dt.call("Page.navigate", url=base + artist_path + "#keep-storage")
            if not wait_for(dt, "!!document.querySelector('#view h1')"):
                odd.append(f"stored trail {stored}: artist page didn't render")
        odd_ok = not odd
        print(f"{'ok  ' if odd_ok else 'FAIL'} odd URLs and stored values still give a page"
              + "".join(f"\n       {e}" for e in odd))

        hostile = hostile_names(dt, base)
        hostile_ok = not hostile
        print(f"{'ok  ' if hostile_ok else 'FAIL'} names, tags and details with markup show as text"
              + "".join(f"\n       {e}" for e in hostile))

        used = [] if args.real else controls(dt, base)
        used_ok = not used
        if not args.real:
            print(f"{'ok  ' if used_ok else 'FAIL'} filter menus, suggestions, start box and page buttons work"
                  + "".join(f"\n       {e}" for e in used))
        failing = load_errors(dt, base)
        failing_ok = not failing
        print(f"{'ok  ' if failing_ok else 'FAIL'} data that fails to load gives a message"
              + "".join(f"\n       {e}" for e in failing))

        logic = [] if args.real else explore_logic(dt, base, data_dir)
        logic_ok = not logic
        if not args.real:
            print(f"{'ok  ' if logic_ok else 'FAIL'} explore lists the right artists in the right order"
                  + "".join(f"\n       {e}" for e in logic))

        if coverage:
            lines, missed, cov_path = coverage.report()
            print(f"site/js coverage: {lines - len(missed)} of {lines} lines of code ran in full "
                  f"({(lines - len(missed)) / lines:.0%}). See {cov_path.relative_to(ROOT)}")

        if not args.real:
            dt.call("Page.navigate", url="about:blank")
            dt.pump(0.3)
            for r in results:
                base_path = BASELINE / (r["name"] + ".png")
                if args.update:
                    base_path.write_bytes(shots[r["name"]])
                    continue
                if not base_path.exists():
                    r["notes"].append("no baseline yet: run py tests/render.py --update to accept it")
                    r["ok"] = False
                    continue
                c = compare(dt, base_path.read_bytes(), shots[r["name"]])
                if c.get("size"):
                    w0, h0, w1, h1 = c["size"]
                    r["notes"].append(f"size changed: baseline {w0}x{h0}, now {w1}x{h1}")
                elif c["changed"] / c["total"] > MAX_CHANGED:
                    r["notes"].append(f"{c['changed']:,} pixels changed ({c['changed'] / c['total']:.2%})")
                    r["diff"] = True
                    (OUTPUT / (r["name"] + ".diff.png")).write_bytes(base64.b64decode(c["diff"]))
                if r["notes"] and r["ok"]:
                    r["ok"] = False
                    print(f"DIFF {r['name']}: {r['notes'][-1]}")

    write_report(results, args.real)
    failed = [r["name"] for r in results if not r["ok"]]
    print(f"\n{len(results) - len(failed)} of {len(results)} screenshots passed"
          + (f"; baselines updated in {BASELINE.relative_to(ROOT)}" if args.update else "")
          + f". Report: {(OUTPUT / 'report.html').relative_to(ROOT)}")
    if failed or not shard_ok or not escape_ok or not odd_ok or not logic_ok or not hostile_ok \
            or not used_ok or not failing_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
