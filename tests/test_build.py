"""build.py: normalising tags and Sounds Like, related artists, and the files the site loads.
Runs the whole build on the invented dataset in tests/fixtures.py."""
import collections
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import build
import page_data
from tests import fixtures as fx


class TextTest(unittest.TestCase):
    def test_norm_tag(self):
        place = build.build_place_words({("Sunshine Coast", "qld")})
        self.assertEqual(build.norm_tag("#Hip-Hop", place), "hip hop")
        self.assertEqual(build.norm_tag("RnB", place), "r&b")
        self.assertEqual(build.norm_tag("Drum N Bass", place), "drum and bass")
        self.assertEqual(build.norm_tag("dream-pop!", place), "dream pop")
        for dropped in ("Australian", "QLD", "#sunshinecoastmusic", "", "x" * 31, "one two three four five"):
            self.assertIsNone(build.norm_tag(dropped, place), dropped)

    def test_ref_key(self):
        self.assertEqual(build.ref_key("The Beatles!"), "beatles")
        self.assertEqual(build.ref_key("Boy & Bear"), build.ref_key("boy and bear"))

    def test_joined_refs(self):
        refs = {"a": ["Adele", "Reneé Rapp"], "b": ["Adele"], "c": ["Fleetwood Mac", "Adele"],
                "d": ["Nick Cave & The Bad Seeds"], "e": ["Nick Cave & The Bad Seeds"],
                "f": ["Adele and Reneé Rapp", "Anna Kendrick & Adele", "Angus and Julia Stone",
                      "Eliza & The Delusionals", "Moss and Fern"]}
        split = build.joined_ref_splitter(refs, {build.ref_key("Moss and Fern")})
        self.assertEqual(split("Adele and Reneé Rapp"), ["Adele", "Reneé Rapp"])   # both cited alone
        self.assertEqual(split("Anna Kendrick & Adele"), ["Anna Kendrick", "Adele"])  # Adele cited by 3
        self.assertEqual(split("Angus and Julia Stone"), ["Angus and Julia Stone"])
        self.assertEqual(split("Eliza & The Delusionals"), ["Eliza & The Delusionals"])
        self.assertEqual(split("Nick Cave & The Bad Seeds"), ["Nick Cave & The Bad Seeds"])  # cited whole twice
        self.assertEqual(split("Moss and Fern"), ["Moss and Fern"])  # a saved artist's name

    def test_merge_typos(self):
        c = collections.Counter({"radiohead": 9, "radioheaad": 1, "tameimpala": 5, "abc": 1, "abd": 1})
        self.assertEqual(build.merge_typos(c), {"radioheaad": "radiohead"})

    def test_genre_name(self):
        self.assertEqual([build.genre_name(g) for g in ("r_b", "hip_hop", "indie", "heavy_metal")],
                         ["R&B", "Hip Hop", "Indie", "Heavy Metal"])

    def test_review_dates_counts_each_review_once(self):
        a = fx.review("r1", 1, "t1")
        dup = dict(a, id="r1-again")  # same reviewer, track and text posted twice
        dropped = [{"id": "r2", "reviewedOn": fx.iso(50)}, {"id": "r1", "reviewedOn": fx.iso(1)}]
        self.assertEqual(len(build.review_dates([a, dup], dropped, [a])), 2)

    def test_shard_of(self):
        # FNV-1a; site/js/data.js shardOf must agree (the render tests check it in a browser).
        self.assertEqual(build.shard_of(""), f"{0x811C9DC5 % 256:02x}")
        self.assertRegex(build.shard_of("moss-arcade"), r"^[0-9a-f]{2}$")
        shards = {build.shard_of(f"artist-{i}") for i in range(2000)}
        self.assertGreater(len(shards), 240)

    def test_freshness(self):
        now = fx.NOW
        new = {"latestUpload": now.date().isoformat(), "reviewBuzz": 0, "plays90": 0}
        old = {"latestUpload": "2020-01-01", "reviewBuzz": 0, "plays90": 0}
        buzz = {"latestUpload": None, "reviewBuzz": 20, "plays90": 3}
        self.assertAlmostEqual(build.freshness(new, now), 2 * __import__("math").exp(-0.5 / 60), places=3)
        self.assertLess(build.freshness(old, now), 0.01)
        self.assertGreater(build.freshness(buzz, now), 1.8)

    def test_reason_text(self):
        self.assertEqual(build.reason_text(build.R_REVIEWED, None, "A", "B"), "A reviewed B")
        self.assertEqual(build.reason_text(build.R_SHARED_TAG, "shoegaze", "A", "B"), "both tagged shoegaze")


class BuildCase(unittest.TestCase):
    """Builds the fixture dataset once for the class."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.index = fx.build_site_data(cls.root)
        cls.docs = {d["slug"]: d for d in cls.index["artists"]}
        cls.out = cls.root / "data" / "build"
        cls.home = json.loads((cls.out / "home.json").read_text(encoding="utf-8"))
        cls.version = cls.home["version"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def related(self, slug):
        return {r["slug"]: [x[0] for x in r["reasons"]] for r in self.docs[slug]["related"]}


class IndexTest(BuildCase):
    def test_counts_and_gone_artists(self):
        self.assertEqual(self.index["counts"], {"artists": 65, "stubs": 1, "episodes": 1, "gone": 1})
        self.assertNotIn("gone-band", self.docs)
        self.assertFalse(any(r["slug"] == "gone-band" for d in self.docs.values() for r in d["related"]))

    def test_artist_document(self):
        d = self.docs["moss-arcade"]
        self.assertEqual((d["name"], d["region"], d["state"], d["genres"]), ("Moss Arcade", "Brisbane", "QLD",
                                                                            ["Indie", "Rock"]))
        self.assertEqual(set(d["tags"]), {"jangle pop", "dream pop", "shoegaze"})  # "Brisbane" is a place
        self.assertEqual(d["soundsLike"], ["Paper Lanterns", "Velvet Kites"])        # lead-in words removed
        self.assertEqual(d["latestUpload"], "2026-12-01")  # the homepage's newer upload counts
        self.assertEqual(d["reviews"], 12)                 # the page's total, not just the newest 20
        self.assertEqual(d["plays"], 1)                    # the episode saved twice counts once
        self.assertEqual(d["pick"], "Low Tide")
        self.assertEqual(set(d["links"]), {"spotify", "instagram"})
        self.assertEqual(d["playedOn"], ["triplej"])

    def test_place_hashtags_and_joined_refs(self):
        d = self.docs["ember-lane"]
        self.assertNotIn("melbournemusic", " ".join(d["tags"]))
        self.assertEqual(d["soundsLike"], ["Bass Theory", "Night Owls"])

    def test_history_feeds_dates_and_links(self):
        d = self.docs["tidal-hum"]
        self.assertEqual(d["latestUpload"], "2026-11-11")
        self.assertEqual(d["lastReviewed"], fx.iso(70)[:10])  # a review that dropped off the page
        self.assertIn(build.R_REVIEWED_BY, self.related("tidal-hum")["salt-choir"])

    def test_related_reasons(self):
        self.assertEqual(self.related("moss-arcade")["tidal-hum"][:2], [build.R_REVIEWED_BY, build.R_CITED_BY])
        self.assertEqual(self.related("tidal-hum")["moss-arcade"][:2], [build.R_REVIEWED, build.R_SAYS_LIKE])
        self.assertEqual(self.docs["moss-arcade"]["related"][0]["slug"], "tidal-hum")  # direct links rank first

    def test_related_lists_are_sorted_and_capped(self):
        for d in self.docs.values():
            scores = [(-r["score"], r["slug"]) for r in d["related"]]
            self.assertEqual(scores, sorted(scores))
            self.assertLessEqual(len(scores), build.RELATED_PER_ARTIST)
            self.assertNotIn(d["slug"], [r["slug"] for r in d["related"]])

    def test_linked_only_artists_become_stubs(self):
        self.assertEqual(self.index["stubs"], {"unsaved-act": "Unsaved Act"})
        self.assertIn("unsaved-act", self.related("ember-lane"))

    def test_regions_and_styles(self):
        regions = {r["region"]: r for r in self.index["regions"]}
        self.assertEqual(regions["Melbourne"]["aliases"], ["Naarm"])
        self.assertEqual(sum(r["artists"] for r in regions.values()), 65)
        counts = [s["artists"] for s in self.index["styles"]]
        self.assertEqual(counts, sorted(counts, reverse=True))


class SiteFilesTest(BuildCase):
    def test_layout(self):
        folder = self.out / self.version
        self.assertEqual(self.version, "20261201T120000")
        self.assertEqual(len(list((folder / "details").glob("*.json"))), build.SHARDS)
        self.assertFalse(list(self.out.rglob("*.tmp")))

    def test_core_rows_and_detail_shards(self):
        core = json.loads((self.out / self.version / "core.json").read_text(encoding="utf-8"))
        self.assertEqual(core["fields"], build.CORE_FIELDS)
        slugs = [r[0] for r in core["rows"]]
        self.assertEqual(slugs, sorted(slugs))
        shard = json.loads((self.out / self.version / "details" / f"{build.shard_of('moss-arcade')}.json")
                           .read_text(encoding="utf-8"))
        det = shard["moss-arcade"]
        self.assertEqual(set(det), {"summary", "soundsLike", "links", "related"})
        row, score, *reasons = det["related"][0]
        self.assertEqual(slugs[row], "tidal-hum")  # related artists point at core rows
        ember = json.loads((self.out / self.version / "details" / f"{build.shard_of('ember-lane')}.json")
                           .read_text(encoding="utf-8"))["ember-lane"]
        self.assertIn("unsaved-act", [r[0] for r in ember["related"]])  # linked-only: by slug

    def test_home(self):
        self.assertEqual(set(self.home), {"version", "builtAt", "counts", "airplayFrom", "regions", "stubs",
                                          "styles", "names", "fresh", "states"})
        self.assertTrue(all(c >= 2 for _, c in self.home["styles"]))
        self.assertEqual(len(self.home["fresh"]["rows"]), build.HOME_FRESH)
        self.assertEqual(self.home["fresh"]["rows"][0][0], "ember-lane")  # uploaded yesterday, 9 reviews
        self.assertEqual(sum(self.home["states"].values()), 65)

    def test_nothing_private_is_published(self):
        """No fans' names, review text or ratings reach the site (readme, Reviews)."""
        text = "".join(p.read_text(encoding="utf-8") for p in self.out.rglob("*.json"))
        for leak in ("Test Listener", "Lovely.", '"rating"', '"body"', "u-fan-"):
            self.assertNotIn(leak, text)

    def test_builds_are_deterministic(self):
        with tempfile.TemporaryDirectory() as other:
            fx.build_site_data(other)
            for p in self.out.rglob("*.json"):
                q = Path(other) / p.relative_to(self.root)
                self.assertEqual(p.read_bytes(), q.read_bytes(), p.name)

    def test_old_versions_are_pruned(self):
        with tempfile.TemporaryDirectory() as other:
            for old in ("20200101T000000", "20210101T000000", "20220101T000000"):
                os.makedirs(os.path.join(other, "data", "build", old))
            Path(other, "data", "build", "explore.js").parent.mkdir(parents=True, exist_ok=True)
            Path(other, "data", "build", "explore.js").write_text("old")
            fx.build_site_data(other)
            left = sorted(os.listdir(os.path.join(other, "data", "build")))
            self.assertEqual(left, ["20220101T000000", "20261201T120000", "home.json"])


class HostileSlugTest(unittest.TestCase):
    """Review S3: slugs from reviews, tracklists and the homepage that aren't valid never
    reach the index or the site files."""

    def test_invalid_slugs_are_left_out(self):
        bad = ["../../etc", "a/b", "Evil", "x y"]
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d) / "data" / "raw"
            fx.write_raw(d)
            rec = fx.artist("hostile-host", "Hostile Host", "Brisbane", "qld", ["indie"],
                            tracks=[fx.track("t-h", "Song", 3)],
                            reviews=[fx.review(f"r-h{i}", 2, "t-h", reviewer=(s, "Name")) for i, s in enumerate(bad)])
            rec["pageProps"]["reviewsByUser"] = {"reviews": [{"id": f"rb{i}", "reviewedOn": fx.iso(2),
                                                              "track": {"id": "x", "artist": {"slug": s}}}
                                                             for i, s in enumerate(bad)]}
            fx.write_json(raw / "artists" / "hostile-host.json", rec)
            bad_profile = fx.artist("../evil", "Evil", "Brisbane", "qld", ["indie"])
            fx.write_json(raw / "artists" / "evil.json", bad_profile)
            ep = fx.episode()
            ep["data"]["documentProps"]["tracklistPrepared"]["items"].append(
                {"title": "x", "artist": "Evil", "unearthedUrl": "/triplejunearthed/artist/Evil"})
            fx.write_json(raw / "episodes" / "tops" / "999.json", dict(ep, episodeId="999"))
            with fx.data_root(d):
                index = build.build(now=fx.NOW)
        slugs = {a["slug"] for a in index["artists"]} | set(index["stubs"])
        slugs |= {r["slug"] for a in index["artists"] for r in a["related"]}
        self.assertIn("hostile-host", slugs)
        for s in slugs:
            self.assertTrue(page_data.is_slug(s), s)
        self.assertNotIn("../evil", slugs)


class WebLinkTest(unittest.TestCase):
    """Review S7: artists' links become hrefs, so only real http(s) URLs are kept."""

    def test_good_links_are_kept_as_given(self):
        for u in ("https://open.spotify.com/artist/x?si=1&nd=1", "http://cheekyleash.com",
                  "https://www.tiktok.com/@_brycen9_", "https://x.bandcamp.com/album/a-b#t=1"):
            self.assertEqual(build.web_link(u), u)

    def test_slash_typos_and_case_are_repaired(self):
        cases = {"https:/www.x.com/a": "https://www.x.com/a", "http:x.com": "http://x.com",
                 "https:///x.com": "https://x.com", "http:// x.com": "http://x.com",
                 "Https://X.com/A": "https://X.com/A", "  https://x.com/a \xa0": "https://x.com/a"}
        for raw, clean in cases.items():
            self.assertEqual(build.web_link(raw), clean, raw)

    def test_other_schemes_and_broken_links_are_dropped(self):
        for u in ("javascript:alert(1)", "JAVASCRIPT:alert(1)", " javascript:alert(1)", "data:text/html,x",
                  "httpjavascript:alert(1)", "http:javascript:alert(1)", "https://x.com\"onmouseover=\"x",
                  "https://x.com/<script>", "spotify:artist:abc", "//x.com", "https://user:pw@x.com",
                  "https://x.com:8080/", "https://instagram/name", "https://https://x.com",
                  "https://x.com/a    https://y.com/b", "https://[::1]/", "https://.x.com", "",
                  None, 5, ["https://x.com"]):
            self.assertIsNone(build.web_link(u), u)

    def test_build_keeps_only_clean_links(self):
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d) / "data" / "raw"
            fx.write_raw(d)
            rec = fx.artist("link-host", "Link Host", "Brisbane", "qld", ["indie"],
                            tracks=[fx.track("t-l", "Song", 3)],
                            links={"Website": "javascript:alert(1)", "Instagram": "https:/instagram.com/lh",
                                   "Youtube": "https://y.com/a  https://y.com/b", "Bandcamp": "https://lh.bandcamp.com"})
            fx.write_json(raw / "artists" / "link-host.json", rec)
            with fx.data_root(d):
                index = build.build(now=fx.NOW)
        links = next(a for a in index["artists"] if a["slug"] == "link-host")["links"]
        self.assertEqual(links, {"instagram": "https://instagram.com/lh", "bandcamp": "https://lh.bandcamp.com"})


class MainTest(unittest.TestCase):
    def test_show_prints_reasons_in_words(self):
        with tempfile.TemporaryDirectory() as root:
            fx.write_raw(root)
            out = io.StringIO()
            with fx.data_root(root), contextlib.redirect_stdout(out), \
                    unittest.mock.patch("sys.argv", ["build.py", "--show", "tidal-hum"]):
                build.main()
            doc = json.loads(out.getvalue())
            self.assertIn("Tidal Hum reviewed Moss Arcade", doc["related"][0]["reasons"])
            self.assertFalse(os.path.exists(os.path.join(root, "data", "build")))  # --show writes nothing


class EmptyBuildTest(unittest.TestCase):
    """Review K5: a run that finds no artists never writes (or replaces) a build."""

    def test_paths_come_from_the_project_folder(self):
        here = Path(build.__file__).resolve().parent
        self.assertEqual(Path(build.RAW), here / "data" / "raw")
        self.assertEqual(Path(build.OUT), here / "data" / "build")

    def test_write_site_refuses_an_empty_index(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "data" / "raw").mkdir(parents=True)
            with fx.data_root(d):
                index = build.build(now=fx.NOW)
                self.assertEqual(index["artists"], [])
                with self.assertRaises(build.EmptyBuild):
                    build.write_site(index)
            self.assertFalse((Path(d) / "data" / "build").exists())

    def test_main_keeps_the_last_good_build(self):
        with tempfile.TemporaryDirectory() as d:
            fx.build_site_data(d)
            home = Path(d) / "data" / "build" / "home.json"
            before = home.read_bytes()
            shutil.rmtree(Path(d) / "data" / "raw" / "artists")
            with fx.data_root(d), unittest.mock.patch("sys.argv", ["build.py"]), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as e:
                build.main()
            self.assertIn("No artists", str(e.exception))
            self.assertEqual(home.read_bytes(), before)


class CorruptRawTest(unittest.TestCase):
    """Review C7: one bad raw file is reported and left out; the build still runs."""

    def test_bad_files_are_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            fx.write_raw(d)
            raw = Path(d) / "data" / "raw"
            (raw / "artists" / "moss-arcade.json").write_bytes(b'{"pageProps": {"profile": {"slug": "moss')
            (raw / "artists" / "a-list.json").write_text("[1, 2]", encoding="utf-8")
            (raw / "homepage" / "20261202T060000Z.json").write_bytes(b"\xff\xfe")
            (raw / "episodes" / "tops" / "999.json").write_text("", encoding="utf-8")
            (raw / "history" / "tidal-hum.json").write_text("{cut", encoding="utf-8")
            out = io.StringIO()
            with fx.data_root(d), contextlib.redirect_stdout(out):
                index = build.build(now=fx.NOW)
        docs = {a["slug"] for a in index["artists"]}
        self.assertNotIn("moss-arcade", docs)
        self.assertIn("tidal-hum", docs)  # its history is unreadable, its record isn't
        self.assertEqual(index["counts"]["artists"], 64)
        self.assertEqual(index["counts"]["episodes"], 1)
        text = out.getvalue()
        self.assertEqual(text.count("skipping unreadable"), 4)
        self.assertIn("ignoring unreadable history", text)


class EdgeCaseTest(unittest.TestCase):
    """Cases the fixture dataset doesn't reach (found by tests/cover.py)."""

    @classmethod
    def setUpClass(cls):
        bad_track = dict(fx.track("t-a1", "Odd Date", 3), uploadedOn="last Tuesday")
        arts = [
            fx.artist("a-one", "A One", "Perth", "wa", ["indie"], sounds_like="Velvet Kites",
                      tracks=[bad_track, fx.track("t-a2", "Fine", 9)],
                      links={"Website": "http://[::1", "Bandcamp": "https://a-one.example/"}),
            fx.artist("b-two", "B Two", "Perth", "wa", ["indie"], sounds_like="Velvet Kitess"),  # a typo
            fx.artist("c-three", "", "Perth", "wa", ["indie"], sounds_like="Velvet Kites"),  # no name
        ]
        # a-one reviewed b-two; the review has since dropped off a-one's page.
        hist = {"slug": "a-one", "fetches": [{"crawledAt": fx.iso(40), "status": 200},
                {"crawledAt": fx.iso(2), "status": 200,
                 "droppedReviewsByUser": [{"id": "r-x", "reviewedOn": fx.iso(50), "trackId": "t-b", "artist": "b-two"}]}]}
        cls.tmp = tempfile.TemporaryDirectory()
        raw = Path(cls.tmp.name) / "data" / "raw"
        for a in arts:
            fx.write_json(raw / "artists" / f"{a['pageProps']['profile']['slug']}.json", a)
        fx.write_json(raw / "history" / "a-one.json", hist)
        with fx.data_root(cls.tmp.name), contextlib.redirect_stdout(io.StringIO()):
            index = build.build(now=fx.NOW)
        cls.docs = {d["slug"]: d for d in index["artists"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def reasons(self, slug, other):
        return [x[0] for r in self.docs[slug]["related"] if r["slug"] == other for x in r["reasons"]]

    def test_review_known_only_from_history_links_both_ways(self):
        self.assertIn(build.R_REVIEWED, self.reasons("a-one", "b-two"))
        self.assertIn(build.R_REVIEWED_BY, self.reasons("b-two", "a-one"))

    def test_sounds_like_typos_are_merged(self):
        self.assertEqual(self.docs["b-two"]["soundsLike"], ["Velvet Kites"])
        self.assertIn(build.R_SHARED_REF, self.reasons("b-two", "a-one"))

    def test_artist_without_a_name_is_named_by_slug(self):
        self.assertEqual(self.docs["c-three"]["name"], "c-three")

    def test_unreadable_dates_and_links_are_left_out(self):
        d = self.docs["a-one"]
        self.assertEqual(d["latestUpload"], fx.iso(9)[:10])
        self.assertEqual(set(d["links"]), {"bandcamp"})


def pp(slug, name=None, tags="", sounds_like="", genres=("indie",), region="Perth", state="wa", reviews=(), by_user=()):
    """A pageProps as load_artists returns it."""
    return fx.artist(slug, name if name is not None else slug.title(), region, state, list(genres), tags=tags,
                     sounds_like=sounds_like, reviews=reviews, by_user=by_user)["pageProps"]


class StageTest(unittest.TestCase):
    """Each stage of build() on its own (review K1), with only what it needs."""

    def test_normalise(self):
        s = build.normalise({
            "a": pp("a", "Moss Arcade", tags="Dream Pop, Perth, moss arcade, shoegaze",
                    sounds_like="For fans of: Velvet Kites and Night Owls"),
            "b": pp("b", tags="dream-pop", sounds_like="Velvet Kites; Moss Arcade", genres=("rock", "indie")),
            "c": pp("c", sounds_like="Velvet Kitess"),
            "d": pp("d", sounds_like="Night Owls"),  # "X and Y" splits when both are known acts
        })
        self.assertEqual(s.tags["a"], {"dream pop", "shoegaze"})  # place and own name dropped
        self.assertEqual(s.refs["a"], {"velvetkites", "nightowls"})  # lead-in removed, "and" split
        self.assertEqual(s.refs["c"], {"velvetkites"})  # a rare misspelling merged
        self.assertEqual(s.ref_df["velvetkites"], 3)
        self.assertEqual(s.ref_name["velvetkites"], "Velvet Kites")
        self.assertEqual(s.tag_df["dream pop"], 2)
        self.assertEqual(s.name_to_slug["mossarcade"], "a")
        self.assertEqual(s.genres["b"], ["rock", "indie"])
        self.assertEqual(s.n, 4)

    def test_inferred_terms(self):
        # Three other artists cite Velvet Kites: two tag themselves shoegaze, one jangle.
        ref_tag = {"vk": collections.Counter({"shoegaze": 2, "jangle": 1})}
        ref_tagged = collections.Counter({"vk": 3})
        got = build.inferred_terms(set(), {"vk"}, ref_tag, ref_tagged, {"vk": "Velvet Kites"})
        self.assertEqual(got, [{"term": "shoegaze", "weight": 0.5, "via": "Velvet Kites"}])
        # The artist's own tags aren't suggested, and its own contribution doesn't count.
        self.assertEqual(build.inferred_terms({"shoegaze"}, {"vk"}, ref_tag, ref_tagged, {}), [])
        # One other citer is too thin to go on.
        self.assertEqual(build.inferred_terms(set(), {"vk"}, ref_tag, collections.Counter({"vk": 1}), {}), [])

    def test_review_links(self):
        artists = {
            "a": pp("a", reviews=[fx.review("r1", 1, "t", ("b", "B")), fx.review("r2", 1, "t")]),  # b reviewed a; a fan
            "b": pp("b", by_user=[fx.review("r3", 1, "t", artist=("stub-act", "Stub Act"))]),  # b reviewed stub-act
        }
        histories = {"a": {"fetches": [{"droppedReviewsByUser": [{"artist": "b"}]}]}, "b": {"fetches": []}}
        home = {"b": {"r4": fx.review("r4", 1, "t", ("c-act", "C Act"))}}
        links, names = build.review_links(artists, histories, home)
        self.assertEqual({k: sorted(v) for k, v in links.items()},
                         {"a": ["b"], "b": ["a", "stub-act"], "c-act": ["b"]})
        self.assertEqual(names, {"b": "B", "stub-act": "Stub Act", "c-act": "C Act"})

    def test_related_artists(self):
        artists = {"a": pp("a", tags="shoegaze, noise", sounds_like="Velvet Kites, Bee Hive"),
                   "bee": pp("bee", "Bee Hive", tags="shoegaze"),
                   "c": pp("c", tags="noise", sounds_like="Velvet Kites"),
                   "f": pp("f", sounds_like="Velvet Kites", genres=("folk",)),
                   "d": pp("d"), "e": pp("e")}
        styles = build.normalise(artists)
        graph = build.link_graph(styles, {"d": {"a"}})
        got = {r["slug"]: [x[0] for x in r["reasons"]] for r in build.related_artists("a", styles, graph, set())}
        self.assertEqual(got["d"], [build.R_REVIEWED_BY])
        self.assertEqual(got["bee"][0], build.R_SAYS_LIKE)
        self.assertIn(build.R_SHARED_REF, got["c"])
        self.assertNotIn("f", got)  # the same reference, but no genre in common: too weak
        self.assertNotIn("d", [r["slug"] for r in build.related_artists("a", styles, graph, {"d"})])  # gone
        # Few links: artists with exactly the same genres fill in.
        lonely = build.related_artists("e", styles, graph, set())
        self.assertEqual([r["reasons"] for r in lonely if r["slug"] == "d"], [[[build.R_GENRE, "Indie"]]])

    def test_artist_document(self):
        raw = build.Raw(artists={"a": pp("a", reviews=[fx.review("r1", 5, "t")])},
                        histories={"a": {"fetches": [{"droppedTracks": [fx.track("old", "Old", 40)],
                                                      "droppedReviews": [{"id": "r0", "reviewedOn": fx.iso(50)}]}]}},
                        gone=set(), home_tracks={"a": {"new": fx.track("new", "New", 1)}}, home_reviews={},
                        plays={"a": [(build.parse_time(fx.iso(10)), "x"), (build.parse_time(fx.iso(100)), "y")]},
                        play_names={}, episodes=1)
        d = build.artist_document("a", raw, build.normalise(raw.artists), fx.NOW)
        self.assertEqual(d["latestUpload"], fx.iso(1)[:10])  # the homepage's newer track
        self.assertEqual((d["plays"], d["plays90"]), (2, 1))
        self.assertEqual((d["reviews"], d["lastReviewed"]), (2, fx.iso(5)[:10]))  # incl. one dropped off
        self.assertNotIn("related", d)

    def test_pick_with_no_title(self):
        """Review C12: a null title once crashed the build."""
        a = fx.artist("a", "A", "Perth", "wa", ["indie"], pick={"id": "t", "title": None})["pageProps"]
        raw = build.Raw(artists={"a": a}, histories={"a": {"fetches": []}}, gone=set(), home_tracks={}, home_reviews={},
                        plays={}, play_names={}, episodes=0)
        self.assertIsNone(build.artist_document("a", raw, build.normalise(raw.artists), fx.NOW)["pick"])


if __name__ == "__main__":
    unittest.main()
