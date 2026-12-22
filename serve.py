"""Local server for the Dirtpile site, laid out like the live host.

    py serve.py [port]          then open http://127.0.0.1:8765/
    py serve.py --dist [port]   serve dist/ instead: exactly what deploy.py would publish

  /data/build/...  files in the project's data/build/ (home.json and so on); anything
                   else under /data/ is a 404, so the raw crawl is never served
  /<file>          site/<file> (index.html, js/, style.css, design/ mockups)
  /artist/<slug>   artist/<slug>.html if there is one (deploy.py writes them into dist/),
                   as on the host
  /explore?place=<place> or ?style=<style> alone
                   pages/<kind>/<slug>.html if there is one (groups.py), as on the host
  anything else    site/index.html, so clean URLs (/explore?place=Brisbane, /artist/nuera)
                   work as they do on the host (.htaccess there). Folders are never listed.

Nothing is cached, so edits show on reload. Pages get the same Content-Security-Policy
as the host, and the same types are gzipped (both read from hosting/.htaccess). Listens
on 127.0.0.1 only.
"""
import functools
import gzip
import html
import http.server
import io
import os
import re
import sys
import urllib.parse
from pathlib import Path

import common

ROOT = common.ROOT
SITE = ROOT / "site"
DATA = ROOT / "data"
HTACCESS = ROOT / "hosting" / ".htaccess"


def host_csp(path=HTACCESS):
    """The Content-Security-Policy the host sends (hosting/.htaccess), so pages served
    here, and the render tests, run under the same policy as the live site."""
    with open(path, encoding="utf-8") as f:
        m = re.search(r'^\s*Header always set Content-Security-Policy "([^"]+)"', f.read(), re.M)
    if not m:
        raise common.Abort(f"No Content-Security-Policy line in {path}")
    return m.group(1)


def host_gzip_types(path=HTACCESS):
    """The content types the host gzips (mod_deflate in hosting/.htaccess). Gzip also
    makes local loads steadier: on the dev machine, antivirus web scanning cuts off some
    local HTTP transfers partway, more often the more bytes they carry (project-history.md, Code notes)."""
    with open(path, encoding="utf-8") as f:
        m = re.search(r"^\s*AddOutputFilterByType DEFLATE (.+)$", f.read(), re.M)
    if not m:
        raise common.Abort(f"No AddOutputFilterByType DEFLATE line in {path}")
    return frozenset(m.group(1).split())


def group_page(query):
    """A place's or style's own copy of the page, for /explore?<kind>=<value> and nothing
    else, as .htaccess finds it on the host; None if there isn't one. The page's og:url
    must name the same value: the host's rules match it exactly (no "Gold Coast ")."""
    import groups
    q = urllib.parse.parse_qsl(query, keep_blank_values=True)
    if len(q) != 1 or q[0][0] not in ("place", "style") or not (name := groups.slug(q[0][1])):
        return None
    share = inside(SITE, ["pages", q[0][0], name[0] + ".html"])
    if not (share and os.path.isfile(share)):
        return None
    with open(share, encoding="utf-8") as f:
        m = re.search(r'<meta property="og:url" content="[^"?]*\?([^"]*)"', f.read())
    own = urllib.parse.parse_qsl(html.unescape(m.group(1))) if m else []
    return share if own == q else None


def inside(folder, parts):
    """folder/parts as a resolved path, or None if it would land outside folder (a link
    pointing elsewhere, say)."""
    root = Path(folder).resolve()
    local = root.joinpath(*parts).resolve()
    return str(local) if local == root or local.is_relative_to(root) else None


class Handler(http.server.SimpleHTTPRequestHandler):
    csp = host_csp()
    gzip_types = host_gzip_types()
    # Browsers run module scripts only when sent as JavaScript, and Python's guess can
    # come from the Windows registry (text/plain on some machines).
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

    def translate_path(self, path):
        """Map a URL path to a file, without the parent class (it decodes %-escapes a
        second time and only knows one folder). Anything that could step out of a folder
        is refused, and the resolved path must still be inside its folder (review S6)."""
        query = path.split("#", 1)[0].partition("?")[2]
        path = urllib.parse.unquote(path.split("?", 1)[0].split("#", 1)[0])
        parts = [p for p in path.split("/") if p not in ("", ".")]
        missing = str(DATA / "__missing__")  # doesn't exist: a 404
        if any(p == ".." or "\\" in p or ":" in p or "\0" in p for p in parts):
            return missing
        if parts[:1] == ["data"]:
            # Only the built site data is served, not the raw crawl. Files only, like the
            # host (Options -Indexes there).
            if parts[1:2] != ["build"]:
                return missing
            local = inside(DATA / "build", parts[2:])
            return local if local and os.path.isfile(local) else missing
        if len(parts) == 2 and parts[0] == "artist":
            share = inside(SITE, ["artist", parts[1] + ".html"])
            if share and os.path.isfile(share):
                return share
        if parts == ["explore"] and (share := group_page(query)):
            return share
        local = inside(SITE, parts)
        # A file, or else the page: folders are never listed (the host has -Indexes).
        return local if local and os.path.isfile(local) else str(SITE / "index.html")

    def send_head(self):
        """The file gzipped, as the host sends it, when the browser accepts gzip and the
        type is one the host compresses; otherwise as the parent class sends it."""
        path = self.translate_path(self.path)
        ctype = self.guess_type(path)
        if (not os.path.isfile(path) or ctype.split(";")[0] not in self.gzip_types
                or "gzip" not in self.headers.get("Accept-Encoding", "")):
            return super().send_head()
        with open(path, "rb") as f:
            body = gzip.compress(f.read(), compresslevel=6)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return io.BytesIO(body)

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
        SITE = ROOT / "dist"
        DATA = SITE / "data"
        if not SITE.is_dir():
            sys.exit("dist/ is missing: run py deploy.py")
    port = int(args[0]) if args else 8765
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=SITE))
    print(f"Dirtpile on http://127.0.0.1:{port}/ (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
