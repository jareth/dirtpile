"""serve.py: the local server lays files out like the host, and never serves the raw crawl."""
import http.server
import os
import tempfile
import threading
import unittest
import urllib.request

import serve


class TranslatePathTest(unittest.TestCase):
    def path(self, url):
        h = serve.Handler.__new__(serve.Handler)
        h.directory = serve.SITE
        return os.path.normpath(h.translate_path(url))

    def test_layout(self):
        self.assertEqual(self.path("/app.js"), os.path.join(serve.SITE, "app.js"))
        self.assertEqual(self.path("/data/build/home.json"), os.path.join(serve.DATA, "build", "home.json"))
        for page in ("/", "/explore?place=Brisbane", "/artist/moss-arcade", "/no/such/page"):
            self.assertEqual(self.path(page), os.path.join(serve.SITE, "index.html"), page)

    def test_raw_data_is_not_served(self):
        for url in ("/data/raw/artists/x.json", "/data/state/crawl.json", "/data"):
            self.assertNotIn(os.sep + "raw" + os.sep, self.path(url))
            self.assertTrue(self.path(url).endswith("__missing__"), url)

    def test_dot_dot_cannot_leave_the_build_folder(self):
        for url in ("/data/build/../raw/x", "/data/build/%2e%2e/raw/x", "/data/build/..%5craw%5cx",
                    "/site/../data/raw/x", "/data/build/../../serve.py"):
            local = self.path(url)
            inside = lambda folder: os.path.commonpath([local, folder]) == folder
            self.assertTrue(local.endswith("__missing__") or inside(os.path.join(serve.DATA, "build"))
                            or inside(serve.SITE), f"{url} -> {local}")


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
