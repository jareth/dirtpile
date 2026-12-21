"""serve.py: the local server lays files out like the host, and never serves the raw crawl."""
import contextlib
import gzip
import http.server
import io
import os
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import serve
from common import Abort


class TranslatePathTest(unittest.TestCase):
    """On a temporary site/ and data/ (with raw files beside the build), so the tests
    don't depend on a real build being there."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.site, self.data = root / "site", root / "data"
        for rel in ("site/index.html", "site/js/main.js", "site/design/marks.html", "data/build/home.json",
                    "data/build/20261220T101500/core.json", "data/raw/artists/x.json",
                    "data/state/crawl.json", "secret.txt"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("x", encoding="utf-8")
        self.root = root
        for name, value in (("SITE", self.site), ("DATA", self.data)):
            patcher = mock.patch.object(serve, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def path(self, url):
        h = serve.Handler.__new__(serve.Handler)
        h.directory = str(self.site)
        return Path(h.translate_path(url)).resolve()

    def served(self, rel):
        return (self.root / rel).resolve()

    def is_missing(self, url):
        local = self.path(url)
        return local.name == "__missing__" and not local.exists()

    def test_layout(self):
        self.assertEqual(self.path("/js/main.js"), self.served("site/js/main.js"))
        self.assertEqual(self.path("/js/main.js?v=1#top"), self.served("site/js/main.js"))
        self.assertEqual(self.path("/data/build/home.json"), self.served("data/build/home.json"))
        self.assertEqual(self.path("/data/build/20261220T101500/core.json"),
                         self.served("data/build/20261220T101500/core.json"))
        self.assertEqual(self.path("/design/marks.html"), self.served("site/design/marks.html"))
        # Folders are never listed: they get the page, like any other path.
        for page in ("/", "/explore?place=Brisbane", "/artist/moss-arcade", "/no/such/page", "/design",
                     "/design/"):
            self.assertEqual(self.path(page), self.served("site/index.html"), page)

    def test_raw_data_is_not_served(self):
        for url in ("/data/raw/artists/x.json", "/data/state/crawl.json", "/data", "/data/",
                    "/data/build", "/data/build/", "/data/build/20261220T101500", "/data/build/nope.json"):
            self.assertTrue(self.is_missing(url), url)

    def test_nothing_outside_the_folders_is_reachable(self):
        """Review S6: every way of spelling ".." or another folder, decoded once or twice."""
        for url in ("/data/build/../raw/artists/x.json", "/data/build/%2e%2e/raw/artists/x.json",
                    "/data/build/%2E%2E/%2E%2E/secret.txt", "/data/build/%252e%252e/raw/artists/x.json",
                    "/data/build/..%5craw%5cartists%5cx.json", "/data/build/..\\raw\\artists\\x.json",
                    "/site/../data/raw/artists/x.json", "/../secret.txt", "/%2e%2e/secret.txt",
                    "/..%2fsecret.txt", "/design/../../secret.txt", "/C:/Windows/win.ini",
                    "/data/build/C:%5cWindows%5cwin.ini", "/js/main.js%00.html"):
            local = self.path(url)
            ok = self.is_missing(url) or local == self.served("site/index.html") \
                or local.is_relative_to(self.served("data/build")) and local.is_file() \
                or local.is_relative_to(self.served("site")) and local.is_file()
            self.assertTrue(ok, f"{url} -> {local}")
            self.assertNotEqual(local, self.served("secret.txt"), url)
            self.assertFalse(local.is_relative_to(self.served("data/raw")), url)

    def test_links_out_of_the_folder_are_refused(self):
        target, link = self.root / "data" / "raw", self.data / "build" / "linked"
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            try:  # Windows without Developer Mode: a directory junction needs no special rights
                import _winapi
                _winapi.CreateJunction(str(target), str(link))
            except (ImportError, OSError):
                self.skipTest("can't make a symlink or junction here")
        self.assertTrue((link / "artists" / "x.json").exists())  # the link itself works
        self.assertTrue(self.is_missing("/data/build/linked/artists/x.json"))


class DistModeTest(unittest.TestCase):
    """py serve.py --dist serves dist/ (what deploy.py uploads) the same way."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("ROOT", "SITE", "DATA"):  # main() changes SITE and DATA: put them back
            patcher = mock.patch.object(serve, name, getattr(serve, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        serve.ROOT = self.root

    def run_main(self, *argv):
        started = {}

        class FakeServer:
            def __init__(self, address, handler):
                started["address"] = address

            def serve_forever(self):
                raise KeyboardInterrupt

        with mock.patch("sys.argv", ["serve.py", *argv]), \
                mock.patch.object(serve.http.server, "ThreadingHTTPServer", FakeServer), \
                contextlib.redirect_stdout(io.StringIO()):
            serve.main()
        return started

    def test_serves_dist_and_still_never_the_raw_crawl(self):
        dist = self.root / "dist"
        for rel in ("index.html", "app.abc123.js", "data/build/home.json", "data/raw/artists/x.json",
                    "artist/nuera.html", "pages/place/Gold-Coast.html", "pages/style/r-and-b.html"):
            (dist / rel).parent.mkdir(parents=True, exist_ok=True)
            (dist / rel).write_text("x", encoding="utf-8")
        for rel, query in (("pages/place/Gold-Coast.html", "place=Gold%20Coast"),
                           ("pages/style/r-and-b.html", "style=r%26b")):
            (dist / rel).write_text(f'<meta property="og:url" content="https://e.test/explore?{query}">',
                                    encoding="utf-8")
        started = self.run_main("--dist", "9999")
        self.assertEqual(started["address"], ("127.0.0.1", 9999))  # this machine only
        h = serve.Handler.__new__(serve.Handler)
        h.directory = serve.SITE
        path = lambda url: Path(h.translate_path(url)).resolve()
        self.assertEqual(path("/app.abc123.js"), (dist / "app.abc123.js").resolve())
        self.assertEqual(path("/data/build/home.json"), (dist / "data/build/home.json").resolve())
        self.assertEqual(path("/artist/x"), (dist / "index.html").resolve())
        self.assertEqual(path("/artist/nuera"), (dist / "artist/nuera.html").resolve())  # as .htaccess
        # One place or style alone gets its own page (groups.py), however it's escaped.
        for url in ("/explore?place=Gold%20Coast", "/explore?place=Gold+Coast"):
            self.assertEqual(path(url), (dist / "pages/place/Gold-Coast.html").resolve())
        self.assertEqual(path("/explore?style=r%26b"), (dist / "pages/style/r-and-b.html").resolve())
        for url in ("/explore?place=Gold+Coast&sort=upload", "/explore?place=Perth", "/explore?style=..%2f..",
                    "/explore?place=Gold+Coast+"):
            self.assertEqual(path(url), (dist / "index.html").resolve(), url)
        self.assertFalse(path("/artist/..%2f..%2fdata%2fraw%2fartists%2fx").exists())  # refused: a 404
        self.assertFalse(path("/data/raw/artists/x.json").exists())

    def test_missing_dist_stops(self):
        with self.assertRaises(SystemExit) as e:
            self.run_main("--dist")
        self.assertIn("py deploy.py", str(e.exception))


class HeadersTest(unittest.TestCase):
    def test_pages_and_data_get_the_host_csp(self):
        server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), lambda *a, **k: serve.Handler(*a, directory=serve.SITE, **k))
        server.log_message = lambda *a: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            for path in ("/", "/explore?style=pop", "/js/main.js"):
                with urllib.request.urlopen(base + path) as r:
                    self.assertEqual(r.headers["Content-Security-Policy"], serve.host_csp(), path)
            # Browsers refuse to run a module sent as anything but JavaScript.
            with urllib.request.urlopen(base + "/js/main.js") as r:
                self.assertEqual(r.headers.get_content_type(), "text/javascript")
        finally:
            server.shutdown()
            server.server_close()

    def test_types_the_host_compresses_are_gzipped(self):
        with tempfile.TemporaryDirectory() as d:
            site = Path(d)
            (site / "index.html").write_text("<p>page</p>" * 50, encoding="utf-8")
            (site / "logo.png").write_bytes(b"png" * 50)
            server = http.server.ThreadingHTTPServer(
                ("127.0.0.1", 0), lambda *a, **k: serve.Handler(*a, directory=str(site), **k))
            server.log_message = lambda *a: None
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                with mock.patch.object(serve, "SITE", site):
                    def get(path, accept):
                        req = urllib.request.Request(base + path, headers={"Accept-Encoding": accept} if accept else {})
                        with urllib.request.urlopen(req) as r:
                            return r.headers, r.read()
                    headers, body = get("/explore", "gzip, deflate, br")
                    self.assertEqual(headers["Content-Encoding"], "gzip")
                    self.assertEqual(headers["Vary"], "Accept-Encoding")
                    self.assertEqual(headers["Content-Security-Policy"], serve.host_csp())
                    self.assertEqual(gzip.decompress(body).decode(), "<p>page</p>" * 50)
                    headers, body = get("/explore", None)  # not asked for: sent as it is
                    self.assertIsNone(headers["Content-Encoding"])
                    self.assertEqual(body.decode(), "<p>page</p>" * 50)
                    headers, body = get("/logo.png", "gzip")  # not a type the host compresses
                    self.assertIsNone(headers["Content-Encoding"])
                    self.assertEqual(body, b"png" * 50)
            finally:
                server.shutdown()
                server.server_close()

    def test_gzip_types_come_from_the_host(self):
        self.assertIn("application/json", serve.host_gzip_types())
        self.assertIn("text/javascript", serve.host_gzip_types())
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".htaccess")
            with open(path, "w", encoding="utf-8") as f:
                f.write("AddType application/json .json\n")
            with self.assertRaises(Abort):
                serve.host_gzip_types(path)

    def test_missing_csp_line_stops(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".htaccess")
            with open(path, "w", encoding="utf-8") as f:
                f.write('Header always set X-Content-Type-Options "nosniff"\n')
            with self.assertRaises(Abort):
                serve.host_csp(path)


if __name__ == "__main__":
    unittest.main()
