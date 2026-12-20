"""scrape_sample.py: the first sampler, with a fake fetcher (nothing touches the network)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import scrape_sample as ss
from fetch import FetchError, RobotsDisallowed
from tests.test_crawl import FakeFetcher
from tests.test_page_data import next_data_page


def home(*slugs):
    tracks = [{"id": f"t{i}", "artist": {"slug": s}} for i, s in enumerate(slugs)]
    return next_data_page({"discoverTracks": tracks, "popularTracks": [], "trackOfTheDay": None})


def artist_page(slug):
    return next_data_page({"profile": {"slug": slug, "tracks": [{"id": "x"}]}, "searchConfig": {"key": "k"}})


class SampleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def run_sample(self, pages, *argv):
        self.fetcher = FakeFetcher(pages)
        printed = io.StringIO()
        with mock.patch.object(ss, "Fetcher", return_value=self.fetcher), \
                mock.patch("sys.argv", ["scrape_sample.py", "--out", str(self.out), *argv]), \
                contextlib.redirect_stdout(printed):
            ss.main()
        return printed.getvalue()

    def artist(self, slug):
        return ss.ARTIST_URL.format(slug=slug)

    def saved(self):
        return sorted(p.stem for p in (self.out / "artists").glob("*.json"))

    def test_saves_the_homepage_and_each_artist_once(self):
        (self.out / "artists").mkdir(parents=True)
        (self.out / "artists" / "old-act.json").write_text("{}", encoding="utf-8")
        out = self.run_sample({ss.HOME_URL: home("new-act", "new-act", "../evil", "old-act", "gone-act", "bad-act"),
                               self.artist("new-act"): artist_page("new-act"),
                               self.artist("gone-act"): None,
                               self.artist("bad-act"): FetchError("HTTP 500")})
        self.assertEqual(self.fetcher.urls, [ss.HOME_URL] + [self.artist(s) for s in ("new-act", "gone-act", "bad-act")])
        self.assertEqual(self.saved(), ["new-act", "old-act"])
        rec = json.loads((self.out / "artists" / "new-act.json").read_text(encoding="utf-8"))
        self.assertNotIn("searchConfig", rec["pageProps"])  # site config is never saved
        snap = json.loads(next((self.out / "homepage").glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(snap["discoverTracksAvailable"], 6)
        self.assertIn("saved=1 skipped=1 404=1 failed=1", out)

    def test_pages_limits_the_tracks(self):
        slugs = [f"act-{i}" for i in range(45)]
        self.run_sample({ss.HOME_URL: home(*slugs), **{self.artist(s): artist_page(s) for s in slugs}},
                        "--pages", "2")
        self.assertEqual(len(self.saved()), 2 * ss.TRACKS_PER_PAGE)

    def test_force_refetches_saved_artists(self):
        (self.out / "artists").mkdir(parents=True)
        (self.out / "artists" / "old-act.json").write_text("{}", encoding="utf-8")
        self.run_sample({ss.HOME_URL: home("old-act"), self.artist("old-act"): artist_page("old-act")}, "--force")
        self.assertIn("pageProps", json.loads((self.out / "artists" / "old-act.json").read_text(encoding="utf-8")))

    def test_stops_after_five_failures(self):
        slugs = [f"act-{i}" for i in range(8)]
        with self.assertRaises(SystemExit) as e:
            self.run_sample({ss.HOME_URL: home(*slugs), **{self.artist(s): FetchError("HTTP 503") for s in slugs}})
        self.assertIn("5 failures", str(e.exception))
        self.assertEqual(len(self.fetcher.urls), 1 + 5)

    def test_stops_when_the_site_or_robots_says_so(self):
        for err in (FetchError("Retry-After 7200", status=429, stop_run=True), RobotsDisallowed("robots.txt")):
            with self.subTest(err=err), self.assertRaises(SystemExit):
                self.run_sample({ss.HOME_URL: home("a", "b"), self.artist("a"): err, self.artist("b"): artist_page("b")})
            self.assertEqual(self.fetcher.urls[-1], self.artist("a"))

    def test_unusable_homepage_stops_with_a_message_and_saves_nothing(self):
        for page in (None, FetchError("HTTP 503"), RobotsDisallowed("robots.txt"),
                     next_data_page({"nothing": "here"}), next_data_page({"discoverTracks": []})):
            with self.subTest(page=page), self.assertRaises(SystemExit) as e:
                self.run_sample({ss.HOME_URL: page})
            self.assertIsInstance(e.exception.code, str)  # a message, not a traceback
            self.assertFalse(self.out.joinpath("homepage").exists())


if __name__ == "__main__":
    unittest.main()
