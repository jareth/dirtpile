"""history.py: what each recrawl no longer shows, kept without review text or names."""
import json
import tempfile
import unittest
from pathlib import Path

import history
from tests import fixtures as fx


def record(tracks=(), reviews=(), by_user=(), **profile):
    a = fx.artist("moss-arcade", profile.pop("name", "Moss Arcade"), profile.pop("region", "Brisbane"), "qld",
                  ["indie"], tracks=tracks, reviews=reviews, by_user=by_user, **profile)
    return a


class FetchEntryTest(unittest.TestCase):
    def test_first_fetch_counts_only(self):
        e = history.fetch_entry(None, record(tracks=[fx.track("t1", "A", 1)], reviews=[fx.review("r1", 1, "t1")]))
        self.assertEqual((e["status"], e["tracks"], e["reviewsTotal"]), (200, 1, 1))
        self.assertNotIn("droppedTracks", e)

    def test_records_what_dropped_off_and_what_changed(self):
        old = record(tracks=[fx.track("t1", "A", 10), fx.track("t2", "B", 5)],
                     reviews=[fx.review("r1", 9, "t1", ("tidal-hum", "Tidal Hum")), fx.review("r2", 3, "t2")],
                     by_user=[fx.review("r9", 4, "x1", artist=("other", "Other"))])
        new = record(tracks=[fx.track("t2", "B", 5)], reviews=[fx.review("r2", 3, "t2")], region="Sydney")
        e = history.fetch_entry(old, new)
        self.assertEqual(e["changed"], ["region"])
        self.assertEqual([t["id"] for t in e["droppedTracks"]], ["t1"])
        self.assertEqual(e["droppedReviews"], [{"id": "r1", "reviewedOn": fx.iso(9), "trackId": "t1",
                                                "reviewerType": "artist", "reviewer": "tidal-hum"}])
        self.assertEqual(e["droppedReviewsByUser"][0]["artist"], "other")

    def test_keeps_no_review_text_ratings_or_fan_names(self):
        old = record(reviews=[fx.review("r1", 9, "t1", body="Secret words")])
        e = json.dumps(history.fetch_entry(old, record()))
        for leak in ("Secret words", "Test Listener", "rating"):
            self.assertNotIn(leak, e)


class FileTest(unittest.TestCase):
    def test_record_fetch_seeds_from_the_old_record(self):
        with tempfile.TemporaryDirectory() as raw:
            old = record(tracks=[fx.track("t1", "A", 10)])
            history.record_fetch(raw, "moss-arcade", old, record())
            h = history.load_history(raw, "moss-arcade")
            self.assertEqual(len(h["fetches"]), 2)
            self.assertEqual(h["fetches"][1]["droppedTracks"][0]["id"], "t1")
            self.assertFalse(history.is_gone(h))
            history.record_gone(raw, "moss-arcade", record())
            self.assertTrue(history.is_gone(history.load_history(raw, "moss-arcade")))
            self.assertTrue((Path(raw) / "history" / "moss-arcade.json").exists())

    def test_gone_with_no_record_or_history(self):
        """A 404 for an artist never saved: history is just the 404."""
        with tempfile.TemporaryDirectory() as d:
            history.record_gone(d, "never-saved", None)
            h = history.load_history(d, "never-saved")
        self.assertEqual([f.get("status") for f in h["fetches"]], [404])
        self.assertTrue(history.is_gone(h))

    def test_missing_history_is_empty(self):
        with tempfile.TemporaryDirectory() as raw:
            self.assertEqual(history.load_history(raw, "x"), {"slug": "x", "fetches": []})
            self.assertFalse(history.is_gone({"fetches": []}))


class SlugTest(unittest.TestCase):
    def test_history_path_rejects_invalid_slugs(self):
        """Review S3: the slug is a file name under data/raw/history."""
        for bad in ("../artists/x", "a/b", "", None):
            with self.assertRaises(ValueError):
                history.history_path("raw", bad)
        self.assertEqual(history.history_path("raw", "-dash"), Path("raw") / "history" / "-dash.json")


class KnownTest(unittest.TestCase):
    def test_combines_current_record_and_history(self):
        rec = record(tracks=[fx.track("t2", "Glass Hours!", 1)], reviews=[fx.review("r2", 1, "t2")],
                     pick={"id": "t3", "title": "Pick"})
        h = {"fetches": [{"droppedTracks": [{"id": "t1", "title": "Low Tide"}],
                          "droppedReviews": [{"id": "r1"}]}]}
        k = history.known(rec, h)
        self.assertEqual(k["tracks"], {"t1", "t2", "t3"})
        self.assertEqual(k["titles"], {"lowtide", "glasshours", "pick"})
        self.assertEqual(k["reviews"], {"r1", "r2"})


if __name__ == "__main__":
    unittest.main()
