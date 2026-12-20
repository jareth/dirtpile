"""crawl.py: queue state, recrawl planning and the fetch loops, with a fake fetcher.
Nothing here touches the network (CLAUDE.md, Crawling rules)."""
import contextlib
import datetime as dt
import io
import json
import tempfile
import unittest
from argparse import Namespace
from unittest import mock
from pathlib import Path

import crawl
import history
from fetch import FetchError
from tests import fixtures as fx
from tests.test_page_data import next_data_page
from common import Abort

REAL_NOW = dt.datetime.now(dt.timezone.utc)


def ago(days):
    """A time `days` before now: plan_recrawls compares with the real clock."""
    return (REAL_NOW - dt.timedelta(days=days)).isoformat(timespec="seconds")


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class FakeFetcher:
    """pages: url -> html, None (404) or an exception to raise."""

    def __init__(self, pages):
        self.pages = pages
        self.urls = []

    def get(self, url, retries=3):
        self.urls.append(url)
        page = self.pages.get(url)
        if isinstance(page, BaseException):
            raise page
        return page

    def get_bytes(self, url, retries=3):
        page = self.get(url, retries)
        return page.encode() if isinstance(page, str) else page


class CrawlCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raw = Path(self.tmp.name) / "raw"
        self.state_path = Path(self.tmp.name) / "state" / "crawl.json"
        self.state = crawl.State(self.raw, self.state_path)

    def save_artist(self, slug, crawled_days_ago, tracks=(), reviews=(), by_user=()):
        rec = fx.artist(slug, slug.title(), "Brisbane", "qld", ["indie"], tracks=tracks, reviews=reviews,
                        by_user=by_user)
        rec["crawledAt"] = ago(crawled_days_ago)
        fx.write_json(self.raw / "artists" / f"{slug}.json", rec)
        return rec

    def save(self, rel, obj):
        fx.write_json(self.raw / rel, obj)


class StateTest(CrawlCase):
    def test_enqueue_skips_saved_missing_and_queued(self):
        self.save_artist("saved", 1)
        self.state.missing_artists["gone"] = ago(1)
        self.assertEqual(self.state.enqueue({"saved", "gone", "new-a", "new-b"}, "test"), 2)
        self.assertEqual(self.state.enqueue({"new-a"}, "again"), 0)
        self.assertEqual(self.state.queue["new-a"]["via"], "test")

    def test_old_missing_list_is_split_on_load(self):
        """Review Q3: one "missing" held both slugs and episode URLs."""
        url = "https://www.abc.net.au/triplej/programs/unearthed/x/123"
        fx.write_json(self.state_path, {"missing": {"gone-act": ago(3), url: ago(4)}})
        state = crawl.State(self.raw, self.state_path)
        self.assertEqual((state.missing_artists, state.missing_episodes), ({"gone-act": ago(3)}, {url: ago(4)}))
        state.save()
        saved = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertNotIn("missing", saved)
        self.assertEqual(crawl.State(self.raw, self.state_path).missing_episodes, {url: ago(4)})

    def test_invalid_slugs_never_become_paths(self):
        """Review S3: a slug like ../state/crawl would write outside data/raw/artists."""
        self.assertEqual(self.state.enqueue({"../state/crawl", "a/b", "Moss", "ok-slug", "-dash"}, "t"), 2)
        self.assertEqual(set(self.state.queue), {"ok-slug", "-dash"})
        for bad in ("../state/crawl", "a/b", "", None):
            with self.assertRaises(ValueError):
                self.state.artist_path(bad)
        self.assertEqual(self.state.artist_path("-dash"), self.raw / "artists" / "-dash.json")

    def test_invalid_slugs_in_the_state_file_are_dropped(self):
        fx.write_json(self.state_path, {"queue": {"../x": {}, "good": {}},
                                        "recrawl": {"a/b": {"reasons": [], "triggered": True}}})
        with contextlib.redirect_stdout(io.StringIO()):
            state = crawl.State(self.raw, self.state_path)
        self.assertEqual(set(state.queue), {"good"})
        self.assertEqual(state.recrawl, {})

    def test_save_and_reload(self):
        self.state.enqueue({"a"}, "t")
        self.assertEqual(self.state.record_failure("b", ValueError("x" * 1000)), 1)
        self.assertEqual(self.state.record_failure("b", ValueError("y")), 2)
        self.state.save()
        again = crawl.State(self.raw, self.state_path)
        self.assertIn("a", again.queue)
        self.assertEqual(again.failed["b"]["count"], 2)
        self.assertLessEqual(len(again.failed["b"]["error"]), 300)


class BatchTest(unittest.TestCase):
    def test_limit(self):
        b = crawl.Batch(2, None)
        with quiet():
            b.ok()
            self.assertTrue(b.more())
            b.ok()
            self.assertFalse(b.more())

    def test_stops_after_consecutive_failures(self):
        b = crawl.Batch(None, None)
        with quiet():
            results = [b.fail() for _ in range(crawl.MAX_CONSECUTIVE_FAILURES)]
        self.assertEqual(results, [True] * (crawl.MAX_CONSECUTIVE_FAILURES - 1) + [False])

    def test_success_resets_failures(self):
        b = crawl.Batch(None, None)
        for _ in range(crawl.MAX_CONSECUTIVE_FAILURES - 1):
            b.fail()
        b.ok()
        self.assertTrue(b.fail())


class SitemapTest(unittest.TestCase):
    XML = """<urlset>
      <url><loc>https://www.abc.net.au/triplejunearthed/programs/tops/tops/101</loc></url>
      <url><loc> https://www.abc.net.au/triplejunearthed/programs/drift/drift/202/ </loc></url>
      <url><loc>https://www.abc.net.au/triplejunearthed/programs/news/303</loc></url>
      <url><loc>https://www.abc.net.au/triplejunearthed/artist/moss-arcade</loc></url>
    </urlset>"""

    def test_parse(self):
        episodes, other = crawl.parse_sitemap(self.XML)
        self.assertEqual([(e["program"], e["id"]) for e in episodes],
                         [("tops", "101"), ("drift", "202"), ("news", "303")])
        self.assertEqual(len(other), 1)
        self.assertEqual([crawl.show_key(e) for e in episodes], ["tops/tops", "drift/drift", "news/-"])

    def test_show_filter(self):
        episodes, _ = crawl.parse_sitemap(self.XML)
        pick = lambda shows: [e["id"] for e in episodes if crawl.show_filter(shows)(e)]
        self.assertEqual(pick("all"), ["101", "202", "303"])
        self.assertEqual(pick(""), ["101", "202", "303"])
        self.assertEqual(pick("tops/tops, news"), ["101", "303"])


class EpisodesTest(CrawlCase):
    def setUp(self):
        super().setUp()
        urls = [f"https://www.abc.net.au/triplejunearthed/programs/tops/tops/{i}" for i in range(1, 6)]
        self.save("sitemap/20261201T000000Z.json", {"episodes": crawl.parse_sitemap(
            "".join(f"<loc>{u}</loc>" for u in urls))[0]})
        self.urls = urls

    def args(self, **kw):
        return Namespace(**{"shows": "all", "limit": None, "max_hours": None, **kw})

    def test_pending_skips_done_missing_failed_and_exhausted(self):
        self.save("episodes/tops/5.json", {})
        self.state.missing_episodes[self.urls[3]] = ago(1)                               # id 4
        self.state.failed[self.urls[2]] = {"count": crawl.MAX_ATTEMPTS_PER_ITEM}  # id 3
        self.state.exhausted["tops/tops"] = "1"
        _, todo = crawl.pending_episodes(self.state, self.args())
        self.assertEqual([e["id"] for e in todo], ["2"])

    def test_fetches_newest_first_and_queues_artists(self):
        page = lambda slug: next_data_page({"data": {"documentProps": {"tracklistPrepared": {"items": [
            {"title": "x", "unearthedUrl": f"https://www.abc.net.au/triplejunearthed/artist/{slug}"}]}}}})
        f = FakeFetcher({self.urls[4]: page("artist-five"), self.urls[3]: None,
                         self.urls[2]: FetchError("HTTP 500"), self.urls[1]: page("artist-two"),
                         self.urls[0]: page("artist-two")})
        with quiet():
            crawl.cmd_episodes(self.state, f, self.args(limit=4))
        self.assertEqual(f.urls, self.urls[4:0:-1])  # ids 5, 4, 3, 2
        self.assertTrue((self.raw / "episodes" / "tops" / "5.json").exists())
        self.assertIn(self.urls[3], self.state.missing_episodes)
        self.assertEqual(self.state.failed[self.urls[2]]["count"], 1)
        self.assertEqual(set(self.state.queue), {"artist-five", "artist-two"})
        saved = json.loads((self.raw / "episodes" / "tops" / "5.json").read_text(encoding="utf-8"))
        self.assertEqual((saved["program"], saved["episodeId"], saved["format"]), ("tops", "5", "next_data"))

    def test_group_is_skipped_after_empty_pages(self):
        urls = [f"https://www.abc.net.au/triplejunearthed/programs/tops/tops/{i}" for i in range(1, 15)]
        self.save("sitemap/20261202T000000Z.json", {"episodes": crawl.parse_sitemap(
            "".join(f"<loc>{u}</loc>" for u in urls))[0]})
        empty = next_data_page({"data": {"documentProps": {"tracklistPrepared": {"items": []}}}})
        f = FakeFetcher({u: empty for u in urls})
        with quiet():
            crawl.cmd_episodes(self.state, f, self.args())
        n = crawl.EMPTY_PAGES_TO_STOP_GROUP
        self.assertEqual(len(f.urls), n)
        self.assertEqual(self.state.exhausted["tops/tops"], str(14 - n + 1))


class PlanRecrawlsTest(CrawlCase):
    def test_each_trigger(self):
        self.save_artist("quiet", 1, tracks=[fx.track("q1", "Q", 1)])
        self.save_artist("uploader", 5, tracks=[fx.track("u1", "Old", 5)])
        self.save_artist("reviewed-on-home", 5, tracks=[fx.track("h1", "H", 5)])
        self.save_artist("popular", 10, tracks=[fx.track("p1", "Hit", 1)])
        self.save_artist("played", 5, tracks=[fx.track("pl1", "Known Song", 5)])
        self.save_artist("reviewed-elsewhere", 5)
        self.save_artist("reviewer", 1, by_user=[{"id": "rv1", "reviewedOn": ago(2),
                                                   "track": {"id": "z", "artist": {"slug": "reviewed-elsewhere"}}}])
        self.save_artist("dormant", 400)
        self.save_artist("gone", 50, tracks=[fx.track("g1", "G", 1)])
        fx.write_json(self.raw / "history" / "gone.json", {"fetches": [{"status": 404, "crawledAt": ago(40)}]})
        artist_ref = lambda s: {"slug": s, "profileName": s}
        self.save("homepage/1.json", {"crawledAt": ago(0), "tracksShowcase": {
            "discoverTracks": [{"id": "u2", "artist": artist_ref("uploader")},
                               {"id": "q1", "artist": artist_ref("quiet")},  # known track: no trigger
                               {"id": "g2", "artist": artist_ref("gone")}],
            "popularTracks": [{"id": "p1", "artist": artist_ref("popular")},
                              {"id": "q1", "artist": artist_ref("quiet")}]},
            "reviewsShowcase": {"reviews": [{"id": "hr", "reviewedOn": ago(1),
                                             "track": {"id": "h1", "artist": artist_ref("reviewed-on-home")}}]}})
        url = "https://www.abc.net.au/triplejunearthed/artist/"
        self.save("episodes/tops/1.json", {"data": {"documentProps": {"tracklistPrepared": {"from": ago(1), "items": [
            {"title": "New Song", "unearthedUrl": url + "played"},
            {"title": "Known  song!", "unearthedUrl": url + "quiet2"}]}}}})  # same title, normalised
        self.save_artist("quiet2", 3, tracks=[fx.track("k", "Known Song", 3)])
        self.state.missing_artists["old-404"] = ago(400)
        self.state.missing_artists["new-404"] = ago(10)
        with quiet():
            due = crawl.plan_recrawls(self.state)
        reasons = {s: d["reasons"] for s, d in due.items()}
        self.assertEqual(reasons, {"uploader": ["upload"], "reviewed-on-home": ["review"], "popular": ["popular"],
                                   "played": ["played"], "reviewed-elsewhere": ["reviewed"], "dormant": ["age"]})
        self.assertFalse(due["dormant"]["triggered"])
        self.assertTrue(due["uploader"]["triggered"])
        self.assertIn("old-404", self.state.queue)
        self.assertNotIn("old-404", self.state.missing_artists)
        self.assertIn("new-404", self.state.missing_artists)
        # A replan keeps when each artist first became due.
        since = due["uploader"]["since"]
        with quiet():
            self.assertEqual(crawl.plan_recrawls(self.state)["uploader"]["since"], since)

    def test_refetched_artist_is_no_longer_due(self):
        self.save_artist("uploader", 5, tracks=[fx.track("u1", "Old", 5)])
        self.save("homepage/1.json", {"crawledAt": ago(2), "tracksShowcase": {
            "discoverTracks": [{"id": "u2", "artist": {"slug": "uploader"}}]}})
        with quiet():
            self.assertIn("uploader", crawl.plan_recrawls(self.state))
        self.save_artist("uploader", 0, tracks=[fx.track("u1", "Old", 5)])
        with quiet():
            self.assertNotIn("uploader", crawl.plan_recrawls(self.state))


class WorklistTest(CrawlCase):
    def test_order_triggered_new_then_age(self):
        self.state.recrawl = {"aged": {"since": "1", "triggered": False}, "hot": {"since": "2", "triggered": True}}
        self.state.queue = {"new1": {}, "hot": {}}
        work = crawl.artist_worklist(self.state, "first")
        got = [next(work), next(work)]
        self.state.queue["found-during-run"] = {}
        got += list(work)
        self.assertEqual(got, [("hot", "recrawl"), ("new1", "new"), ("found-during-run", "new"), ("aged", "recrawl")])
        self.assertEqual(list(crawl.artist_worklist(self.state, "none")),
                         [("new1", "new"), ("hot", "new"), ("found-during-run", "new")])
        self.assertEqual(list(crawl.artist_worklist(self.state, "only")), [("hot", "recrawl"), ("aged", "recrawl")])


class ArtistsTest(CrawlCase):
    def page(self, slug, **extra):
        return next_data_page({"profile": {"slug": slug, "profileName": slug, "tracks": []},
                               "reviewsOnArtist": {"reviews": []}, "searchConfig": {"key": "never-saved"}, **extra})

    def run_artists(self, pages, **kw):
        f = FakeFetcher({crawl.ARTIST_URL.format(slug=s): p for s, p in pages.items()})
        with quiet():
            crawl.cmd_artists(self.state, f, Namespace(**{"recrawl": "none", "limit": None, "max_hours": None, **kw}))
        return f

    def test_saves_new_artists_and_queues_their_links(self):
        self.state.queue = {"new-one": {}, "missing-one": {}, "broken": {}}
        linked = {"reviewsByUser": {"reviews": [{"track": {"artist": {"slug": "linked-act"}}}]}}
        self.run_artists({"new-one": self.page("new-one", **linked), "missing-one": None,
                          "broken": FetchError("HTTP 503"), "linked-act": self.page("linked-act")})
        rec = json.loads((self.raw / "artists" / "new-one.json").read_text(encoding="utf-8"))
        self.assertNotIn("searchConfig", rec["pageProps"])
        self.assertEqual(rec["pageProps"]["profile"]["slug"], "new-one")
        self.assertTrue((self.raw / "artists" / "linked-act.json").exists())  # found and fetched this run
        self.assertIn("missing-one", self.state.missing_artists)
        self.assertEqual(self.state.failed["broken"]["count"], 1)
        self.assertEqual(list(self.state.queue), ["broken"])
        self.assertEqual(len(history.load_history(self.raw, "new-one")["fetches"]), 1)

    def test_recrawl_records_history_and_404_marks_gone(self):
        self.save_artist("old-act", 30, tracks=[fx.track("t1", "Dropped", 30)])
        self.save_artist("removed", 400)  # due by age
        self.state.recrawl = {"old-act": {"since": "1", "reasons": ["age"], "triggered": True},
                              "removed": {"since": "1", "reasons": ["age"], "triggered": True}}
        self.run_artists({"old-act": self.page("old-act"), "removed": None}, recrawl="only")
        h = history.load_history(self.raw, "old-act")
        self.assertEqual([t["id"] for t in h["fetches"][-1]["droppedTracks"]], ["t1"])
        self.assertTrue(history.is_gone(history.load_history(self.raw, "removed")))
        self.assertTrue((self.raw / "artists" / "removed.json").exists())  # the record is kept
        self.assertEqual(self.state.recrawl, {})

    # Review C1, C2: only the site's failures count against an item. A local problem or
    # a bug stops the run with its own error, with the state saved and nothing marked.
    def test_locked_file_is_not_a_robots_block_or_a_site_failure(self):
        self.state.queue = {"new-one": {}}
        with mock.patch.object(crawl, "write_json", side_effect=PermissionError(13, "file in use")):
            with self.assertRaises(PermissionError):
                self.run_artists({"new-one": self.page("new-one")})
        self.assertEqual(self.state.failed, {})
        self.assertIn("new-one", self.state.queue)

    def test_bug_is_not_counted_as_a_site_failure(self):
        self.state.queue = {"a": {}, "b": {}}
        with mock.patch.object(crawl.history, "record_fetch", side_effect=KeyError("fetches")):
            with self.assertRaises(KeyError):
                self.run_artists({"a": self.page("a"), "b": self.page("b")})
        self.assertEqual(self.state.failed, {})

    def test_malformed_page_is_a_site_failure(self):
        """Review C8: a page whose data breaks the parser is recorded, not a crash."""
        self.state.queue = {"odd": {}, "fine": {}}
        broken = next_data_page({"profile": ["not", "a", "dict"]})
        self.run_artists({"odd": broken, "fine": self.page("fine")})
        self.assertEqual(self.state.failed["odd"]["count"], 1)
        self.assertTrue((self.raw / "artists" / "fine.json").exists())

    def test_site_asking_us_to_go_away_stops_the_run(self):
        self.state.queue = {"a": {}, "b": {}}
        with self.assertRaises(FetchError):
            self.run_artists({"a": FetchError("HTTP 429", 429, stop_run=True), "b": self.page("b")})
        self.assertFalse((self.raw / "artists" / "b.json").exists())
        self.assertEqual(self.state.failed, {})

    def test_items_set_aside_after_max_attempts(self):
        self.state.queue = {"stuck": {}}
        self.state.failed["stuck"] = {"count": crawl.MAX_ATTEMPTS_PER_ITEM}
        f = self.run_artists({"stuck": self.page("stuck")})
        self.assertEqual(f.urls, [])

    def test_wrong_page_counts_as_a_failure(self):
        self.state.queue = {"asked-for": {}}
        self.run_artists({"asked-for": self.page("someone-else")})
        self.assertEqual(self.state.failed["asked-for"]["count"], 1)
        self.assertFalse((self.raw / "artists" / "asked-for.json").exists())


class RebuildTest(CrawlCase):
    def test_queue_from_raw_files(self):
        fx.write_raw(self.tmp.name, extra=False)
        self.state = crawl.State(Path(self.tmp.name) / "data" / "raw", self.state_path)
        self.state.missing_artists["not-saved-yet"] = ago(1)
        with quiet():
            crawl.cmd_rebuild(self.state, Namespace())
        # Referred to by the homepage review, never saved itself.
        self.assertEqual(set(self.state.queue), {"unsaved-act"})



class LockTest(CrawlCase):
    """Review C6: one crawl command at a time."""

    def test_second_run_stops_with_the_first_runs_process_id(self):
        lock = self.state_path.with_suffix(".lock")
        with crawl.CrawlLock(lock):
            with self.assertRaises(Abort) as e:
                with crawl.CrawlLock(lock):
                    self.fail("got the lock twice")
            self.assertIn(str(crawl.os.getpid()), str(e.exception))
        with crawl.CrawlLock(lock):  # free again once the first is done
            pass

    def test_lock_is_freed_when_a_run_fails(self):
        lock = self.state_path.with_suffix(".lock")
        with self.assertRaises(KeyError):
            with crawl.CrawlLock(lock):
                raise KeyError("bug")
        with crawl.CrawlLock(lock):
            pass

    def main(self, *argv):
        with mock.patch("sys.argv", ["crawl.py", *argv, "--raw", str(self.raw), "--state", str(self.state_path)]), \
                mock.patch.object(crawl, "Fetcher", return_value=mock.Mock(requests=0)), quiet():
            crawl.main()

    def test_commands_take_the_lock_but_status_does_not(self):
        with crawl.CrawlLock(self.state_path.with_suffix(".lock")):
            self.main("status")
            for command in ("rebuild", "due", "artists"):
                with self.assertRaises(SystemExit, msg=command) as e:
                    self.main(command)
                self.assertIn("Another crawl command is running", str(e.exception))

    def test_robots_refusal_stops_the_run_with_state_saved(self):
        with mock.patch.object(crawl, "cmd_artists", side_effect=crawl.RobotsDisallowed("robots.txt disallows x")):
            with self.assertRaises(SystemExit) as e:
                self.main("artists")
        self.assertIn("robots.txt disallows x", str(e.exception))
        self.assertTrue(self.state_path.exists())

    def test_bug_stops_the_run_with_a_traceback_and_state_saved(self):
        with mock.patch.object(crawl, "cmd_artists", side_effect=ZeroDivisionError("bug")):
            with self.assertRaises(ZeroDivisionError):
                self.main("artists")
        self.assertTrue(self.state_path.exists())


class CorruptStateTest(CrawlCase):
    """A state file that can't be read stops with how to recover, never a raw traceback
    and never a silent reset (its 404s and failures can't be rebuilt)."""

    def setUp(self):
        super().setUp()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)

    def test_unreadable_state_file_stops_with_a_way_out(self):
        for content in (b"{not json", b"[1, 2]", b"\xff\xfe\x00garbage"):
            self.state_path.write_bytes(content)
            with self.assertRaises(crawl.StateFileError) as e:
                crawl.State(self.raw, self.state_path)
            self.assertIn("crawl.py rebuild", str(e.exception))
            self.assertEqual(self.state_path.read_bytes(), content)  # left as it was

    def test_main_turns_it_into_a_message(self):
        self.state_path.write_text("{not json", encoding="utf-8")
        for command in ("status", "rebuild"):
            argv = ["crawl.py", command, "--raw", str(self.raw), "--state", str(self.state_path)]
            with mock.patch("sys.argv", argv), \
                    quiet(), self.assertRaises(SystemExit) as e:
                crawl.main()
            self.assertIn("Can't read the state file", str(e.exception))


class SitemapCommandTest(CrawlCase):
    def sitemap(self, body):
        f = FakeFetcher({crawl.SITEMAP_URL: body})
        with quiet():
            crawl.cmd_sitemap(self.state, f, Namespace())
        return json.loads(next((self.raw / "sitemap").glob("*.json")).read_text(encoding="utf-8"))

    def test_plain_and_gzipped(self):
        import gzip
        for body in (SitemapTest.XML.encode(), gzip.compress(SitemapTest.XML.encode())):
            for p in (self.raw / "sitemap").glob("*.json") if (self.raw / "sitemap").exists() else []:
                p.unlink()
            saved = self.sitemap(body)
            self.assertEqual([e["id"] for e in saved["episodes"]], ["101", "202", "303"])
            self.assertEqual(len(saved["otherUrls"]), 1)

    def test_missing_or_empty_sitemap_stops_without_saving(self):
        for body in (None, b"<urlset></urlset>"):
            with self.assertRaises(Abort):
                self.sitemap(body)
            self.assertFalse((self.raw / "sitemap").exists())


class HomepageCommandTest(CrawlCase):
    TRACKS = {"discoverTracks": [{"id": "t1", "artist": {"slug": "from-tracks"}}]}
    REVIEWS = {"reviews": [{"id": "r1", "track": {"artist": {"slug": "from-reviews"}}}]}

    def homepage(self, page_props):
        f = FakeFetcher({crawl.HOME_URL: next_data_page(page_props) if page_props is not None else None})
        with quiet():
            crawl.cmd_homepage(self.state, f, Namespace())
        return json.loads(next((self.raw / "homepage").glob("*.json")).read_text(encoding="utf-8"))

    def test_saves_sections_and_queues_their_artists(self):
        saved = self.homepage({"tracksShowcase": self.TRACKS, "reviewsShowcase": self.REVIEWS,
                               "searchConfig": {"key": "never-saved"}})
        self.assertIn("reviewsShowcase", saved)
        self.assertNotIn("searchConfig", saved)
        self.assertEqual(set(self.state.queue), {"from-tracks", "from-reviews"})
        self.assertTrue(self.state_path.exists())

    def test_falls_back_to_the_track_lists(self):
        saved = self.homepage({"somewhere": self.TRACKS})
        self.assertEqual(saved["tracksShowcase"], self.TRACKS)
        self.assertEqual(set(self.state.queue), {"from-tracks"})

    def test_nothing_usable_stops_without_saving(self):
        for props in (None, {"nothing": "here"}):
            with self.assertRaises(Abort):
                self.homepage(props)
            self.assertFalse((self.raw / "homepage").exists())


class OfflineCommandTest(CrawlCase):
    def args(self, **kw):
        return Namespace(**{"shows": crawl.DEFAULT_SHOWS, "delay": 15.0, "show": 20, **kw})

    def test_status_counts(self):
        self.save_artist("a", 1)
        self.save_artist("b", 1)
        self.state.enqueue({"c"}, "t")
        self.state.missing_artists["gone"] = ago(1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            crawl.cmd_status(self.state, self.args())
        text = out.getvalue()
        for line in ("Artists saved:   2", "Artists queued:  1", "404s recorded:   1",
                     "Episodes to go:  unknown (no sitemap yet)"):
            self.assertIn(line, text)

    def test_due_lists_what_the_plan_found(self):
        self.save_artist("old-act", 400)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            crawl.cmd_due(self.state, self.args())
        self.assertIn("old-act", self.state.recrawl)
        self.assertIn("old-act: age", out.getvalue())


class MainTest(CrawlCase):
    def main(self, *argv, fetcher=None):
        with mock.patch("sys.argv", ["crawl.py", *argv, "--raw", str(self.raw), "--state", str(self.state_path)]), \
                mock.patch.object(crawl, "Fetcher", return_value=fetcher or mock.Mock(requests=0)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                crawl.main()
        return out.getvalue()

    def test_ctrl_c_saves_progress_to_carry_on_from(self):
        """The crawler's promise: stop any time, run the same command again to go on."""
        self.state.queue = {"first": {}, "second": {}, "third": {}}
        self.state.save()
        page = lambda slug: next_data_page({"profile": {"slug": slug, "tracks": []}})
        f = FakeFetcher({crawl.ARTIST_URL.format(slug="first"): page("first"),
                         crawl.ARTIST_URL.format(slug="second"): KeyboardInterrupt()})
        f.requests = 2
        out = self.main("artists", "--recrawl", "none", fetcher=f)
        self.assertIn("progress saved", out)
        again = crawl.State(self.raw, self.state_path)
        self.assertEqual(list(again.queue), ["second", "third"])
        self.assertTrue((self.raw / "artists" / "first.json").exists())
        with crawl.CrawlLock(self.state_path.with_suffix(".lock")):  # and the lock is free
            pass

    def test_bad_arguments_stop_before_any_request(self):
        for argv in (["fetch-everything"], ["artists", "--recrawl", "sometimes"], ["artists", "--limit", "x"]):
            with mock.patch("sys.argv", ["crawl.py", *argv]), contextlib.redirect_stderr(io.StringIO()), \
                    mock.patch.object(crawl, "Fetcher") as fetcher, self.assertRaises(SystemExit):
                crawl.main()
            fetcher.assert_not_called()

    def test_delay_under_15_seconds_is_refused(self):
        import fetch
        with mock.patch.object(fetch.urllib.robotparser.RobotFileParser, "read",
                               side_effect=AssertionError("no network in tests")), \
                mock.patch("sys.argv", ["crawl.py", "artists", "--delay", "5", "--raw", str(self.raw),
                                        "--state", str(self.state_path)]), self.assertRaises(SystemExit) as e:
            crawl.main()
        self.assertIn("at least 15", str(e.exception))


class CorruptRawTest(CrawlCase):
    """Review C7: unreadable saved files are reported, never a traceback, and the
    crawler never fetches over raw data it can't read (it can't be rebuilt)."""

    def setUp(self):
        super().setUp()
        self.save_artist("fine-act", 400)
        self.save_artist("broken-act", 400)
        self.save_artist("broken-history", 400)
        (self.raw / "artists" / "broken-act.json").write_text('{"pageProps": {', encoding="utf-8")
        self.save("history/broken-history.json", {})
        (self.raw / "history" / "broken-history.json").write_bytes(b"\xff\xfe")
        self.before = {p.name: p.read_bytes() for p in self.raw.rglob("broken-*.json")}

    def test_planning_and_rebuild_skip_them(self):
        with quiet():
            crawl.plan_recrawls(self.state)
            crawl.cmd_rebuild(self.state, Namespace())
        self.assertIn("fine-act", self.state.recrawl)
        self.assertIn("broken-history", self.state.recrawl)  # planned on its record alone

    def test_artists_are_set_aside_without_fetching(self):
        self.state.recrawl = {s: {"since": "1", "reasons": ["age"], "triggered": True}
                              for s in ("broken-act", "broken-history", "fine-act")}
        page = lambda slug: next_data_page({"profile": {"slug": slug, "tracks": []}})
        f = FakeFetcher({crawl.ARTIST_URL.format(slug=s): page(s) for s in self.state.recrawl})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            crawl.cmd_artists(self.state, f, Namespace(recrawl="only", limit=None, max_hours=None))
        self.assertEqual(f.urls, [crawl.ARTIST_URL.format(slug="fine-act")])
        self.assertEqual({p.name: p.read_bytes() for p in self.raw.rglob("broken-*.json")}, self.before)
        # The unreadable record isn't planned at all (planning reports it); the unreadable
        # history is planned on the record alone, then set aside before fetching.
        self.assertIn("skipping unreadable", out.getvalue())
        self.assertIn("broken-act.json", out.getvalue())
        self.assertEqual(set(self.state.failed), {"broken-history"})
        self.assertEqual(out.getvalue().count("Move it aside"), 1)

    def test_unreadable_sitemap_stops_with_what_to_do(self):
        for body in (b"{cut", b'{"episodes": "no"}'):
            self.save("sitemap/20261201T000000Z.json", {})
            (self.raw / "sitemap" / "20261201T000000Z.json").write_bytes(body)
            with self.assertRaises(Abort) as e:
                crawl.pending_episodes(self.state, Namespace(shows="all"))
            self.assertIn("py crawl.py sitemap", str(e.exception))


class RunLimitsTest(CrawlCase):
    """Cases found by tests/cover.py: the ways a run stops early, and work it skips."""

    def setUp(self):
        super().setUp()
        urls = [f"https://www.abc.net.au/triplejunearthed/programs/tops/tops/{i}" for i in range(1, 9)]
        self.save("sitemap/20261201T000000Z.json", {"episodes": crawl.parse_sitemap(
            "".join(f"<loc>{u}</loc>" for u in urls))[0]})
        self.urls = urls[::-1]  # newest first, the order they're fetched in

    def args(self, **kw):
        return Namespace(**{"shows": "all", "limit": None, "max_hours": None, "recrawl": "none", **kw})

    def test_max_hours_stops_the_run(self):
        clock = iter([0, 0, 1800, 3600 + 1])  # start, then before each item
        with mock.patch.object(crawl.time, "monotonic", lambda: next(clock)):
            batch = crawl.Batch(None, 1)
            with quiet():
                self.assertEqual([batch.more(), batch.more(), batch.more()], [True, True, False])

    def test_episodes_stop_after_failures_in_a_row(self):
        f = FakeFetcher({u: FetchError("HTTP 503") for u in self.urls})
        with quiet():
            crawl.cmd_episodes(self.state, f, self.args())
        self.assertEqual(len(f.urls), crawl.MAX_CONSECUTIVE_FAILURES)
        self.assertEqual(len(self.state.failed), crawl.MAX_CONSECUTIVE_FAILURES)

    def test_episodes_stop_when_the_site_says_go_away(self):
        f = FakeFetcher({self.urls[0]: FetchError("HTTP 429, Retry-After 7200", status=429, stop_run=True)})
        with quiet(), self.assertRaises(FetchError):
            crawl.cmd_episodes(self.state, f, self.args())
        self.assertEqual(self.state.failed, {})  # the site's request, not the item's fault

    def test_no_sitemap_says_what_to_run(self):
        (self.raw / "sitemap" / "20261201T000000Z.json").unlink()
        with self.assertRaises(Abort) as e:
            crawl.pending_episodes(self.state, self.args())
        self.assertIn("py crawl.py sitemap", str(e.exception))

    def test_artists_limit_and_already_saved(self):
        self.save_artist("saved-before", 1)
        self.state.queue = {"saved-before": {}, "one": {}, "two": {}, "three": {}}
        page = lambda slug: next_data_page({"profile": {"slug": slug, "tracks": []}})
        f = FakeFetcher({crawl.ARTIST_URL.format(slug=s): page(s) for s in ("one", "two", "three")})
        with quiet():
            crawl.cmd_artists(self.state, f, self.args(limit=2))
        self.assertEqual(f.urls, [crawl.ARTIST_URL.format(slug=s) for s in ("one", "two")])
        self.assertEqual(list(self.state.queue), ["three"])  # saved-before dropped unfetched

    def test_parse_time_tolerates_junk(self):
        for junk in (None, "", "soon", 42):
            self.assertIsNone(crawl.parse_time(junk))
        self.assertEqual(crawl.parse_time("2026-12-01T00:00:00Z").tzinfo, dt.timezone.utc)

    def test_status_with_a_sitemap_and_items_set_aside(self):
        self.state.exhausted["news/-"] = "40"
        self.state.failed = {"stuck-act": {"count": crawl.MAX_ATTEMPTS_PER_ITEM, "error": "HTTP 500"},
                             "once": {"count": 1, "error": "HTTP 500"}}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            crawl.cmd_status(self.state, self.args(shows=crawl.DEFAULT_SHOWS, delay=15.0))
        text = out.getvalue()
        self.assertIn("Episodes to go:  ", text)
        self.assertIn("sitemap 20261201T000000Z.json", text)
        self.assertIn("Skipped group:   news/- at id 40", text)
        self.assertIn("Failing:         2 (1 set aside after", text)
        self.assertIn("  stuck-act: HTTP 500", text)

    def test_main_runs_the_offline_commands_without_a_fetcher(self):
        self.save_artist("old-act", 400)
        for command, check in (("due", lambda: "old-act" in crawl.State(self.raw, self.state_path).recrawl),
                               ("rebuild", lambda: self.state_path.exists())):
            argv = ["crawl.py", command, "--raw", str(self.raw), "--state", str(self.state_path)]
            with mock.patch("sys.argv", argv), \
                    mock.patch.object(crawl, "Fetcher", side_effect=AssertionError("no fetching")), quiet():
                crawl.main()
            self.assertTrue(check(), command)


class TriggerTest(unittest.TestCase):
    """Each recrawl trigger on its own (review K3), on hand-made artist summaries."""
    NOW = dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc)

    def art(self, crawled_days_ago=30, active_days_ago=None, tracks=(), titles=(), reviews=(), by_user=None,
            gone=False):
        d = lambda n: self.NOW - dt.timedelta(days=n) if n is not None else None
        return {"crawledAt": d(crawled_days_ago), "active": d(active_days_ago), "gone": gone,
                "known": {"tracks": set(tracks), "titles": set(titles), "reviews": set(reviews)},
                "reviewsByUser": by_user}

    def day(self, n):
        return (self.NOW - dt.timedelta(days=n)).isoformat()

    def test_homepage(self):
        arts = {"a": self.art(tracks={"t-old"}, reviews={"r-old"}), "b": self.art(crawled_days_ago=3)}
        snap = {"crawledAt": self.day(1), "tracksShowcase": {
            "discoverTracks": [{"id": "t-old", "artist": {"slug": "a"}}, {"id": "t-new", "artist": {"slug": "a"}}],
            "popularTracks": [{"id": "x", "artist": {"slug": "b"}}],  # our copy of b is only 2 days older
            "trackOfTheDay": {"id": "y", "artist": {"slug": "a"}}},
            "reviewsShowcase": {"reviews": [
                {"id": "r-old", "reviewedOn": self.day(2), "track": {"artist": {"slug": "a"}}},
                {"id": "r-new", "reviewedOn": self.day(2), "track": {"artist": {"slug": "a"}}},
                {"id": "r-before", "reviewedOn": self.day(40), "track": {"artist": {"slug": "a"}}}]}}
        self.assertEqual(sorted(crawl.homepage_triggers(arts, [snap])),
                         [("a", "popular", True), ("a", "review", True), ("a", "upload", True)])
        old_snap = dict(snap, crawledAt=self.day(40))  # taken before our fetch: nothing new
        self.assertNotIn(("a", "upload", True), list(crawl.homepage_triggers(arts, [old_snap])))

    def test_played_uses_the_first_play_of_a_title(self):
        arts = {"a": self.art(titles={"knownsong"})}
        url = "https://www.abc.net.au/triplejunearthed/artist/a"
        ep = lambda days, title: {"data": {"documentProps": {"tracklistPrepared": {
            "from": self.day(days), "items": [{"title": title, "unearthedUrl": url}]}}}}
        self.assertEqual(list(crawl.played_triggers(arts, [ep(5, "Known Song"), ep(5, "New Song")])),
                         [("a", "played", True)])
        # First played before our fetch, again after: we'd have seen it then.
        self.assertEqual(list(crawl.played_triggers(arts, [ep(60, "Old Song"), ep(5, "Old Song")])), [])

    def test_reviewed(self):
        by_user = {"reviews": [{"id": "r1", "reviewedOn": self.day(5), "track": {"artist": {"slug": "b"}}},
                               {"id": "r2", "reviewedOn": self.day(5), "track": {"artist": {"slug": "c"}}},
                               {"id": "r3", "reviewedOn": self.day(5), "track": {"artist": {"slug": "a"}}}]}
        arts = {"a": self.art(by_user=by_user), "b": self.art(), "c": self.art(reviews={"r2"})}
        self.assertEqual(list(crawl.reviewed_triggers(arts)), [("b", "reviewed", True)])

    def test_age_depends_on_activity(self):
        arts = {"busy": self.art(crawled_days_ago=30, active_days_ago=10),      # every 28 days
                "quiet": self.art(crawled_days_ago=30, active_days_ago=100),    # every 75
                "dormant": self.art(crawled_days_ago=364, active_days_ago=900),  # yearly
                "never": self.art(crawled_days_ago=None)}
        self.assertEqual(list(crawl.age_triggers(arts, self.NOW)), [("busy", "age", False)])

    def test_due_merges_and_skips_gone_or_unsaved(self):
        arts = {"a": self.art(), "gone": self.art(gone=True)}
        due = crawl.due_recrawls(arts, [("a", "age", False), ("a", "played", True), ("gone", "upload", True),
                                        ("unsaved", "reviewed", True)])
        self.assertEqual(due, {"a": {"reasons": {"age", "played"}, "triggered": True}})

    def test_recheck_missing(self):
        state = mock.Mock(missing_artists={"old": self.day(400), "recent": self.day(10)},
                          queue={})
        self.assertEqual(crawl.recheck_missing(state, self.NOW), 1)
        self.assertEqual(set(state.missing_artists), {"recent"})
        self.assertEqual(state.queue["old"]["via"], "recheck-404")


class SaveArtistTest(CrawlCase):
    """Saving one fetched artist, apart from the loop around it (review K3)."""

    def test_new_artist(self):
        self.state.queue = {"new-act": {}}
        self.state.failed = {"new-act": {"count": 1}}
        page = next_data_page({"profile": {"slug": "new-act", "tracks": []},
                               "reviewsByUser": {"reviews": [{"track": {"artist": {"slug": "linked-act"}}}]}})
        added = crawl.save_artist(self.state, "new-act", crawl.ARTIST_URL.format(slug="new-act"), page, None)
        self.assertEqual(added, 1)
        self.assertEqual(set(self.state.queue), {"linked-act"})
        self.assertEqual(self.state.failed, {})
        self.assertTrue((self.raw / "artists" / "new-act.json").exists())
        self.assertEqual(history.load_history(self.raw, "new-act")["fetches"][0]["status"], 200)

    def test_wrong_page_saves_nothing(self):
        self.state.queue = {"new-act": {}}
        with self.assertRaises(crawl.PageFormatError):
            crawl.save_artist(self.state, "new-act", "u", next_data_page({"profile": {"slug": "other"}}), None)
        self.assertEqual(set(self.state.queue), {"new-act"})
        self.assertFalse((self.raw / "artists").exists())

    def test_missing_artist(self):
        old = self.save_artist("was-here", 10)
        self.state.queue = {"never-here": {}}
        self.state.recrawl = {"was-here": {"reasons": ["age"]}}
        crawl.record_missing_artist(self.state, "never-here", None)
        crawl.record_missing_artist(self.state, "was-here", old)
        self.assertEqual(set(self.state.missing_artists), {"never-here"})
        self.assertEqual((self.state.queue, self.state.recrawl), ({}, {}))
        self.assertTrue(history.is_gone(history.load_history(self.raw, "was-here")))


if __name__ == "__main__":
    unittest.main()

