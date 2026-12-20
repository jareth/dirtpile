"""Local server for the Topsoil site, laid out like the live host.

    py serve.py [port]          then open http://127.0.0.1:8765/
    py serve.py --dist [port]   serve dist/ instead: exactly what deploy.py would publish

  /data/...        the project's data/ folder (the build: data/build/home.json and so on)
  /<file>          site/<file> (index.html, app.js, style.css, design/ mockups)
  anything else    site/index.html, so clean URLs (/explore?place=Brisbane, /artist/nuera)
                   work as they do on the host (.htaccess there)

Nothing is cached, so edits show on reload. Pages get the same Content-Security-Policy
as the host (read from hosting/.htaccess). Listens on 127.0.0.1 only.
"""
import http.server
import os
import posixpath
import re
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.abspath(__file__))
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


class Handler(http.server.SimpleHTTPRequestHandler):
    csp = host_csp()

    def translate_path(self, path):
        path = path.split("?", 1)[0].split("#", 1)[0]
        # Resolve %-escapes and ".." first, as the parent class does, so the check below
        # sees the folder actually served (/data/build/../raw would otherwise pass it).
        path = posixpath.normpath(urllib.parse.unquote(path))
        if path == "/data" or path.startswith("/data/"):
            # Only the built site data is served, not the raw crawl.
            build = os.path.join(DATA, "build")
            local = super().translate_path(path).replace(os.path.join(SITE, "data"), DATA, 1)
            if not path.startswith("/data/build/") or os.path.commonpath([local, build]) != build:
                return os.path.join(DATA, "__missing__")
            return local
        local = super().translate_path(path)
        if os.path.isfile(local) or (os.path.isdir(local) and path.endswith("/") and path != "/"):
            return local
        return os.path.join(SITE, "index.html")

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
