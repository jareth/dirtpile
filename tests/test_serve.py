"""serve.py: the local server lays files out like the host, and never serves the raw crawl."""
import os
import unittest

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


if __name__ == "__main__":
    unittest.main()
