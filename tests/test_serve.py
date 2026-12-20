"""serve.py: the local server lays files out like the host, and never serves the raw crawl."""
import http.server
import os
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import serve


class TranslatePathTest(unittest.TestCase):
    """On a temporary site/ and data/ (with raw files beside the build), so the tests
    don't depend on a real build being there."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.site, self.data = root / "site", root / "data"
        for rel in ("site/index.html", "site/app.js", "site/design/marks.html", "data/build/home.json",
                    "data/build/20261220T101500/core.json", "data/raw/artists/x.json",
                    "data/state/crawl.json", "secret.txt"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("x", encoding="utf-8")
        self.root = root
        for name, value in (("SITE", str(self.site)), ("DATA", str(self.data))):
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
        self.assertEqual(self.path("/app.js"), self.served("site/app.js"))
        self.assertEqual(self.path("/app.js?v=1#top"), self.served("site/app.js"))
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
                    "/data/build/C:%5cWindows%5cwin.ini", "/app.js%00.html"):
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


class HeadersTest(unittest.TestCase):
    def test_pages_and_data_get_the_host_csp(self):
        server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), lambda *a, **k: serve.Handler(*a, directory=serve.SITE, **k))
        server.log_message = lambda *a: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            for path in ("/", "/explore?style=pop", "/app.js"):
                with urllib.request.urlopen(base + path) as r:
                    self.assertEqual(r.headers["Content-Security-Policy"], serve.host_csp(), path)
        finally:
            server.shutdown()
            server.server_close()

    def test_missing_csp_line_stops(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".htaccess")
            with open(path, "w", encoding="utf-8") as f:
                f.write('Header always set X-Content-Type-Options "nosniff"\n')
            with self.assertRaises(SystemExit):
                serve.host_csp(path)


if __name__ == "__main__":
    unittest.main()
