"""Local server for the Topsoil site, laid out like the live host.

    py serve.py [port]          then open http://127.0.0.1:8765/
    py serve.py --dist [port]   serve dist/ instead: exactly what deploy.py would publish

  /data/build/...  files in the project's data/build/ (home.json and so on); anything
                   else under /data/ is a 404, so the raw crawl is never served
  /<file>          site/<file> (index.html, js/, style.css, design/ mockups)
  anything else    site/index.html, so clean URLs (/explore?place=Brisbane, /artist/nuera)
                   work as they do on the host (.htaccess there). Folders are never listed.

Nothing is cached, so edits show on reload. Pages get the same Content-Security-Policy
as the host (read from hosting/.htaccess). Listens on 127.0.0.1 only.
"""
import http.server
import os
import re
import sys
import urllib.parse
from pathlib import Path

import common

ROOT = str(common.ROOT)
SITE = os.path.join(ROOT, "site")
DATA = os.path.join(ROOT, "data")
HTACCESS = os.path.join(ROOT, "hosting", ".htaccess")


def host_csp(path=HTACCESS):
    """The Content-Security-Policy the host sends (hosting/.htaccess), so pages served
    here, and the render tests, run under the same policy as the live site."""
    with open(path, encoding="utf-8") as f:
        m = re.search(r'^\s*Header always set Content-Security-Policy "([^"]+)"', f.read(), re.M)
    if not m:
        sys.exit(f"No Content-Security-Policy line in {path}")
    return m.group(1)


def inside(folder, parts):
    """folder/parts as a resolved path, or None if it would land outside folder (a link
    pointing elsewhere, say)."""
    root = Path(folder).resolve()
    local = root.joinpath(*parts).resolve()
    return str(local) if local == root or local.is_relative_to(root) else None


class Handler(http.server.SimpleHTTPRequestHandler):
    csp = host_csp()
    # Browsers run module scripts only when sent as JavaScript, and Python's guess can
    # come from the Windows registry (text/plain on some machines).
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

    def translate_path(self, path):
        """Map a URL path to a file, without the parent class (it decodes %-escapes a
        second time and only knows one folder). Anything that could step out of a folder
        is refused, and the resolved path must still be inside its folder (review S6)."""
        path = urllib.parse.unquote(path.split("?", 1)[0].split("#", 1)[0])
        parts = [p for p in path.split("/") if p not in ("", ".")]
        missing = os.path.join(DATA, "__missing__")  # doesn't exist: a 404
        if any(p == ".." or "\\" in p or ":" in p or "\0" in p for p in parts):
            return missing
        if parts[:1] == ["data"]:
            # Only the built site data is served, not the raw crawl. Files only, like the
            # host (Options -Indexes there).
            if parts[1:2] != ["build"]:
                return missing
            local = inside(os.path.join(DATA, "build"), parts[2:])
            return local if local and os.path.isfile(local) else missing
        local = inside(SITE, parts)
        # A file, or else the page: folders are never listed (the host has -Indexes).
        return local if local and os.path.isfile(local) else os.path.join(SITE, "index.html")

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", self.csp)
        super().end_headers()

    def log_message(self, fmt, *args):
        if not (len(args) > 1 and str(args[1]).startswith(("2", "3"))):  # errors only
            super().log_message(fmt, *args)


def main():
    global SITE, DATA
    args = sys.argv[1:]
    if "--dist" in args:
        args.remove("--dist")
        SITE = os.path.join(ROOT, "dist")
        DATA = os.path.join(SITE, "data")
        if not os.path.isdir(SITE):
            sys.exit("dist/ is missing: run py deploy.py")
    port = int(args[0]) if args else 8765
    handler = lambda *a, **k: Handler(*a, directory=SITE, **k)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"Topsoil on http://127.0.0.1:{port}/ (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
