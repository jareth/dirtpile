"""cards.py without a browser: what a card shows, how images are named, and what the cache
keeps. The drawing itself is checked by the render tests (tests/render.py)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cards
from tests import fixtures as fx

ROOT = Path(__file__).resolve().parent.parent


class CardInputsTest(unittest.TestCase):
    A = {"slug": "moss", "name": "Moss", "region": "Brisbane", "state": "QLD", "genres": ["Indie", "Rock"],
         "tags": ["indie", "jangle pop"] + [f"t{i}" for i in range(10)],
         "inferred": [[f"i{i}", 0.5, "Someone"] for i in range(10)], "plays": 3, "latestUpload": "2026-12-01"}

    def test_shows_only_stable_facts(self):
        got = cards.card_inputs(self.A, {"soundsLike": ["A", "B", "C", "D"], "summary": "bio"})
        self.assertEqual(got, {"slug": "moss", "name": "Moss", "region": "Brisbane", "state": "QLD",
                               "genres": ["Indie", "Rock"], "tags": ["jangle pop"] + [f"t{i}" for i in range(7)],
                               "inferred": [f"i{i}" for i in range(8)], "soundsLike": ["A", "B", "C"]})

    def test_sparse_artist(self):
        got = cards.card_inputs({"slug": "x", "name": "X", "genres": [], "tags": [], "inferred": []}, {})
        self.assertEqual((got["region"], got["tags"], got["inferred"], got["soundsLike"]), (None, [], [], []))

    def test_name_follows_what_the_card_shows(self):
        inputs = cards.card_inputs(self.A, {})
        name = cards.card_name(inputs, "design")
        self.assertRegex(name, r"^moss\.[0-9a-f]{10}\.png$")
        self.assertEqual(name, cards.card_name(dict(inputs), "design"))
        self.assertNotEqual(name, cards.card_name({**inputs, "name": "Moss!"}, "design"))
        self.assertNotEqual(name, cards.card_name(inputs, "design 2"))
        # Counts and dates aren't on the card, so they don't redraw it.
        self.assertEqual(name, cards.card_name(cards.card_inputs({**self.A, "plays": 99, "latestUpload": None}, {}),
                                               "design"))


class CacheTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        fx.build_site_data(Path(cls.tmp.name))
        cls.build = Path(cls.tmp.name) / "data" / "build"
        cls.version = json.loads((cls.build / "home.json").read_text(encoding="utf-8"))["version"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.cache = Path(work.name) / "cards"
        self.site = Path(work.name) / "site"
        shutil.copytree(ROOT / "site", self.site)

    def draw(self, slugs_ok=lambda s: True):
        with mock.patch.object(cards, "draw_missing", side_effect=self.fake_draw) as drawn:
            names = cards.draw(self.build, self.version, slugs_ok, cache=self.cache, site=self.site, log=lambda m: None)
        return names, drawn

    @staticmethod
    def fake_draw(data_dir, missing, cache, log, workers):
        for name, _ in missing:
            cards.save(cache / name, b"png")

    def test_draws_only_what_is_missing_and_drops_the_rest(self):
        names, drawn = self.draw()
        self.assertEqual(len(drawn.call_args[0][1]), len(names))
        self.assertEqual(sorted(p.name for p in self.cache.glob("*.png")), sorted(names.values()))
        (self.cache / "gone.0000000000.png").write_bytes(b"old")
        (self.cache / "preview").mkdir()
        (self.cache / "preview" / "x.png").write_bytes(b"look")
        again, drawn = self.draw()
        self.assertEqual(again, names)
        self.assertFalse(drawn.called)
        self.assertFalse((self.cache / "gone.0000000000.png").exists())
        self.assertTrue((self.cache / "preview" / "x.png").exists())  # cards.py <slug> output stays
        self.assertEqual(list(self.cache.glob("*.tmp")), [])

    def test_a_design_change_redraws_everything(self):
        names, _ = self.draw()
        css = self.site / "cards" / "card.css"
        css.write_text(css.read_text(encoding="utf-8") + "\n.x {}\n", encoding="utf-8")
        again, drawn = self.draw()
        self.assertEqual(len(drawn.call_args[0][1]), len(names))
        self.assertTrue(set(again.values()).isdisjoint(names.values()))

    def test_only_the_slugs_asked_for(self):
        names, _ = self.draw(lambda s: s == "moss-arcade")
        self.assertEqual(list(names), ["moss-arcade"])

    def test_a_failed_browser_stops_with_the_reason(self):
        def broken(base, todo, cache, progress, errors, loading):
            errors.append("Abort: the card page didn't load")
        with mock.patch.object(cards, "draw_some", side_effect=broken), \
                self.assertRaises(cards.Abort) as e:
            cards.draw(self.build, self.version, lambda s: True, cache=self.cache, site=self.site, log=lambda m: None)
        self.assertIn("didn't load", str(e.exception))
        self.assertIn("run again", str(e.exception))


if __name__ == "__main__":
    unittest.main()
