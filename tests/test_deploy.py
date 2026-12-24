"""deploy.py: assembling dist/, the publishing guard, and the upload order. ssh and scp
are never run: subprocess is replaced with a recorder."""
import contextlib
import gzip
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import deploy
import serve
import uncomment
from tests import fixtures as fx
from common import Abort

ROOT = Path(__file__).resolve().parent.parent
# The font files style.css asks for: Latin and Latin Extended for each family.
FONTS = ("syne-latin.woff2", "syne-latin-ext.woff2", "dm-sans-latin.woff2", "dm-sans-latin-ext.woff2")


class DeployCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        fx.build_site_data(cls.root)
        cls.built = cls.root / "data" / "build"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        # A copy of the site, hosting files and build for each test to change freely.
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        w = Path(self.work.name)
        shutil.copytree(ROOT / "site", w / "site")
        shutil.copytree(ROOT / "hosting", w / "hosting")
        shutil.copytree(self.built, w / "build")
        shutil.copytree(self.root / "data" / "raw", w / "raw")
        patches = {"SITE": w / "site", "HOSTING": w / "hosting", "BUILD": w / "build", "DIST": w / "dist",
                   "RAW": w / "raw", "CARD_CACHE": w / "cards"}
        for name, path in patches.items():
            p = mock.patch.object(deploy, name, path)
            p.start()
            self.addCleanup(p.stop)
        # Drawing the cards needs a browser (cards.py; tests/test_cards.py and the render
        # tests cover it): here each card is a placeholder named as cards.py names them.
        p = mock.patch.object(deploy.cards, "draw", side_effect=self.fake_draw)
        self.draw = p.start()
        self.addCleanup(p.stop)
        self.w = w
        self.version = json.loads((w / "build" / "home.json").read_text(encoding="utf-8"))["version"]

    @staticmethod
    def fake_draw(build, version, slugs_ok, cache, site, groups):
        names = {slug: name for slug, (name, _) in deploy.cards.plan(build, version, slugs_ok, site).items()}
        names |= {name: deploy.cards.card_name(inputs, "design", name) for name, inputs in groups.items()}
        Path(cache).mkdir(parents=True, exist_ok=True)
        for name in names.values():
            (Path(cache) / name).write_bytes(b"png")
        return names

    def assemble(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return deploy.assemble()


class AssembleTest(DeployCase):
    def test_dist_layout(self):
        version, names = self.assemble()
        dist = self.w / "dist"
        self.assertEqual(version, self.version)
        self.assertRegex(names["js"], r"^js/[0-9a-f]{10}$")
        self.assertRegex(names["style.css"], r"^style\.[0-9a-f]{10}\.css$")
        for f in (f"{names['js']}/main.js", names["style.css"], "index.html", ".htaccess", "robots.txt",
                  "data/build/home.json", f"data/build/{version}/core.json", f"data/build/{version}/details/00.json"):
            self.assertTrue((dist / f).is_file(), f)
        page = (dist / "index.html").read_text(encoding="utf-8")
        self.assertIn(f'<script type="module" src="/{names["js"]}/main.js">', page)
        self.assertEqual(re.findall(r'"/js/(?![0-9a-f]{10}/)[^"]*"', page), [])  # every module URL moved
        modules = sorted(p.name for p in (self.w / "site" / "js").iterdir())
        self.assertEqual(sorted(p.name for p in (dist / names["js"]).iterdir()), modules)
        for name in modules:  # the modules as written, less their comments
            source = (self.w / "site" / "js" / name).read_text(encoding="utf-8")
            self.assertEqual((dist / names["js"] / name).read_text(encoding="utf-8"), uncomment.js(source))
        published = [page, (dist / names["style.css"]).read_text(encoding="utf-8")]
        published += [(dist / names["js"] / n).read_text(encoding="utf-8") for n in modules]
        for text in published:  # no notes on the project's scripts reach the public site
            self.assertNotRegex(text, r"<!--|/\*|\b\w+\.py\b")
        # The page names its data version and preloads that data and the two main fonts.
        self.assertIn(f'<meta name="data-version" content="{version}">', page)
        for f in ("home", "core"):
            self.assertIn(f'<link rel="preload" href="/data/build/{version}/{f}.json" as="fetch" crossorigin', page)
        fonts = re.findall(r'<link rel="preload" href="/fonts/([^"]+)" as="font"', page)
        main_fonts = ("dm-sans-latin.woff2", "syne-latin.woff2")
        self.assertEqual(sorted(fonts), sorted(names[f"fonts/{n}"] for n in main_fonts))
        self.assertTrue((dist / "fonts" / fonts[0]).is_file())
        # The version folder has its own home.json, and a gzip -9 copy of every file.
        folder = dist / "data" / "build" / version
        self.assertEqual((folder / "home.json").read_bytes(), (dist / "data" / "build" / "home.json").read_bytes())
        plain = sorted(folder.rglob("*.json"))
        self.assertEqual(names["gzipped"], len(plain))
        for path in plain:
            self.assertEqual(gzip.decompress(path.with_name(path.name + ".gz").read_bytes()), path.read_bytes())
        self.assertFalse((dist / "design").exists())  # mockups stay local
        self.assertFalse((dist / "cards" / "card.html").exists())  # so does the card page (site/cards/)

    def test_names_follow_content(self):
        _, first = self.assemble()
        with open(self.w / "site" / "style.css", "a", encoding="utf-8") as f:
            f.write("\n.changed { color: red; }\n")
        _, second = self.assemble()
        self.assertEqual(first["js"], second["js"])
        self.assertNotEqual(first["style.css"], second["style.css"])
        with open(self.w / "site" / "js" / "html.js", "a", encoding="utf-8") as f:  # any module
            f.write("\nexport const changed = 1;\n")
        _, third = self.assemble()
        self.assertNotEqual(second["js"], third["js"])
        self.assertEqual(second["style.css"], third["style.css"])
        self.assertEqual(deploy.hashed("a.js", b"x"), deploy.hashed("a.js", b"x"))

    def test_missing_build_folder_stops(self):
        shutil.rmtree(self.w / "build" / self.version)
        with self.assertRaises(Abort):
            self.assemble()

    def test_index_must_refer_to_each_file_once(self):
        page = self.w / "site" / "index.html"
        text = page.read_text(encoding="utf-8")
        for broken in (text.replace('"/js/main.js"', '"/js/main.js?v=1"'),
                       text.replace('"/style.css"', '"/style.css?v=1"')):
            page.write_text(broken, encoding="utf-8")
            with self.assertRaises(Abort):
                self.assemble()

    def test_index_referring_to_a_missing_module_stops(self):
        """A preload of a module that's gone would 404 on every page load."""
        page = self.w / "site" / "index.html"
        page.write_text(page.read_text(encoding="utf-8").replace(
            "</head>", '<link rel="modulepreload" href="/js/gone.js">\n</head>'), encoding="utf-8")
        with self.assertRaises(Abort) as e:
            self.assemble()
        self.assertIn("gone.js", str(e.exception))

    def test_artist_pages_carry_each_artists_preview(self):
        version, names = self.assemble()
        dist = self.w / "dist"
        core = json.loads((dist / "data" / "build" / version / "core.json").read_text(encoding="utf-8"))
        slugs = [row[core["fields"].index("slug")] for row in core["rows"]]
        self.assertEqual(names["artist pages"], len(slugs))
        self.assertEqual(sorted(p.stem for p in (dist / "artist").iterdir()), sorted(slugs))
        self.assertTrue((dist / "share.png").is_file())
        page = (dist / "artist" / "moss-arcade.html").read_text(encoding="utf-8")
        self.assertIn("<title>Moss Arcade · Dirtpile</title>", page)
        self.assertIn('<meta property="og:title" content="Moss Arcade · Dirtpile">', page)
        self.assertIn(f'<meta property="og:url" content="{deploy.SITE_URL}/artist/moss-arcade">', page)
        self.assertIn(f'<link rel="canonical" href="{deploy.SITE_URL}/artist/moss-arcade">', page)
        self.assertIn('content="Indie / Rock artist from Brisbane, QLD.', page)
        card = names["cards"]["moss-arcade"]
        self.assertRegex(card, r"^moss-arcade\.[0-9a-f]{10}\.png$")
        self.assertIn(f'<meta property="og:image" content="{deploy.SITE_URL}/cards/{card}">', page)
        self.assertIn('<meta property="og:image:alt" content="Moss Arcade on Dirtpile">', page)
        self.assertEqual(sorted(p.name for p in (dist / "cards").iterdir()), sorted(names["cards"].values()))
        # The site's own page keeps the Dirtpile card.
        index = (dist / "index.html").read_text(encoding="utf-8")
        self.assertIn(f'<meta property="og:image" content="{deploy.SITE_URL}/share.png">', index)
        # Otherwise the same page: same code, same styles.
        strip = lambda t: re.sub(r"<title>.*?</title>|<meta (name|property)=\"(description|og:[\w:]+)\"[^>]*>|"
                                 r"<link rel=\"canonical\"[^>]*>", "", t)
        self.assertEqual(strip(page).split(), strip(index).split())

    def test_artist_page_text_is_escaped(self):
        self.assertEqual(deploy.share_page(
            '<title>x</title><meta name="description" content="x"><meta property="og:title" content="x">'
            '<meta property="og:description" content="x"><meta property="og:image" content="x">'
            '<meta property="og:image:alt" content="x">',
            '<b>"Q" & A</b> · Dirtpile', 'say "hi" <now>', "https://e.test/artist/q",
            "https://e.test/cards/q.png", '"Q" on Dirtpile'),
            '<title>&lt;b&gt;&quot;Q&quot; &amp; A&lt;/b&gt; · Dirtpile</title>'
            '<meta name="description" content="say &quot;hi&quot; &lt;now&gt;">'
            '<meta property="og:title" content="&lt;b&gt;&quot;Q&quot; &amp; A&lt;/b&gt; · Dirtpile">'
            '<meta property="og:description" content="say &quot;hi&quot; &lt;now&gt;">\n'
            '<meta property="og:url" content="https://e.test/artist/q">\n'
            '<link rel="canonical" href="https://e.test/artist/q">'
            '<meta property="og:image" content="https://e.test/cards/q.png">'
            '<meta property="og:image:alt" content="&quot;Q&quot; on Dirtpile">')

    def test_places_and_styles_get_pages_with_their_own_preview(self):
        _, names = self.assemble()
        dist = self.w / "dist"
        page = (dist / "pages" / "place" / "Brisbane.html").read_text(encoding="utf-8")
        self.assertIn("<title>Brisbane · Dirtpile</title>", page)
        self.assertIn(f'<meta property="og:url" content="{deploy.SITE_URL}/explore?place=Brisbane">', page)
        card = names["cards"]["place_Brisbane"]
        self.assertIn(f'<meta property="og:image" content="{deploy.SITE_URL}/cards/{card}">', page)
        self.assertIn('<meta property="og:image:alt" content="Brisbane on Dirtpile">', page)
        self.assertRegex(page, r'<meta name="description" content="\d+ artists from Brisbane, QLD on triple j')
        self.assertTrue((dist / "cards" / card).is_file())
        self.assertTrue((dist / "pages" / "place" / "QLD.html").is_file())
        state = (dist / "pages" / "place" / "QLD.html").read_text(encoding="utf-8")
        self.assertIn("<title>Queensland · Dirtpile</title>", state)
        self.assertEqual(names["group pages"], len(list((dist / "pages").rglob("*.html"))))
        # The site's own page and an artist's keep theirs.
        self.assertIn(f"{deploy.SITE_URL}/share.png", (dist / "index.html").read_text(encoding="utf-8"))

    def test_htaccess_gets_rules_for_the_odd_names(self):
        with mock.patch.object(deploy.groups, "special_rules", return_value=["  # rule one", "  # rule two"]):
            self.assemble()
        ht = (self.w / "dist" / ".htaccess").read_text(encoding="utf-8")
        self.assertIn(deploy.SPECIAL_MARK + "  # rule one\n  # rule two\n", ht)
        self.assertEqual(ht.replace("  # rule one\n  # rule two\n", ""),
                         (self.w / "hosting" / ".htaccess").read_text(encoding="utf-8"))
        (self.w / "hosting" / ".htaccess").write_text("RewriteEngine On\n", encoding="utf-8")
        with self.assertRaises(Abort):
            self.assemble()

    def test_cards_are_drawn_for_plain_slugs_from_this_build(self):
        version, _ = self.assemble()
        args, kw = self.draw.call_args
        self.assertEqual(args[:2], (self.w / "build", version))
        self.assertTrue(args[2]("-fig") and not args[2]("../x"))  # deploy.SLUG_RE
        self.assertEqual((kw["cache"], kw["site"]), (self.w / "cards", self.w / "site"))
        self.assertIn("place_Brisbane", kw["groups"])
        self.assertEqual(kw["groups"]["place_Brisbane"]["kind"], "group")

    def test_index_without_a_preview_tag_stops(self):
        page = self.w / "site" / "index.html"
        page.write_text(re.sub(r'<meta property="og:title"[^>]*>', "", page.read_text(encoding="utf-8")),
                        encoding="utf-8")
        with self.assertRaises(Abort) as e:
            self.assemble()
        self.assertIn("og:title", str(e.exception))

    def test_missing_share_image_stops(self):
        (self.w / "site" / "share.png").unlink()
        with self.assertRaises(Abort) as e:
            self.assemble()
        self.assertIn("share_card.py", str(e.exception))

    def test_odd_slugs_get_no_artist_page(self):
        """A slug that isn't plain never becomes a file name (the .htaccess rule matches the same)."""
        for slug in ("-fig", "a-b-1"):
            self.assertTrue(deploy.SLUG_RE.fullmatch(slug), slug)
        for slug in ("../x", "a/b", "A", "a b", "a.html", ""):
            self.assertFalse(deploy.SLUG_RE.fullmatch(slug), slug)

    def fake_fonts(self):
        """Stand-in font files under the names style.css uses, plus a licence."""
        fonts = self.w / "site" / "fonts"
        shutil.rmtree(fonts, ignore_errors=True)
        fonts.mkdir()
        for name in FONTS:
            (fonts / name).write_bytes(name.encode())
        (fonts / "OFL-Syne.txt").write_text("licence", encoding="utf-8")
        return fonts

    def test_fonts_are_hashed_and_css_points_at_them(self):
        """.htaccess caches .woff2 for a year as immutable, so font names must change with content."""
        fonts = self.fake_fonts()
        _, names = self.assemble()
        dist = self.w / "dist"
        css = (dist / names["style.css"]).read_text(encoding="utf-8")
        for name in FONTS:
            out = names[f"fonts/{name}"]
            self.assertRegex(out, r"^[\w-]+\.[0-9a-f]{10}\.woff2$")
            self.assertEqual((dist / "fonts" / out).read_bytes(), (fonts / name).read_bytes())
            self.assertIn(f'url("/fonts/{out}")', css)
            self.assertNotIn(f"/fonts/{name}", css)
            self.assertFalse((dist / "fonts" / name).exists())
        self.assertEqual((dist / "fonts" / "OFL-Syne.txt").read_text(encoding="utf-8"), "licence")
        # A changed font changes its own name and style.css's, nothing else.
        (fonts / "syne-latin.woff2").write_bytes(b"new")
        _, again = self.assemble()
        self.assertNotEqual(names["fonts/syne-latin.woff2"], again["fonts/syne-latin.woff2"])
        self.assertEqual(names["fonts/dm-sans-latin.woff2"], again["fonts/dm-sans-latin.woff2"])
        self.assertNotEqual(names["style.css"], again["style.css"])
        self.assertEqual(names["js"], again["js"])

    def test_css_referring_to_a_missing_font_stops(self):
        fonts = self.fake_fonts()
        (fonts / "syne-latin.woff2").unlink()
        with self.assertRaises(Abort) as e:
            self.assemble()
        self.assertIn("syne-latin.woff2", str(e.exception))


class PublishGuardTest(DeployCase):
    """check_data stops a deploy if the build has fields the site isn't meant to publish."""

    def test_fixture_build_passes(self):
        deploy.check_data(self.version)

    def test_field_lists_match_build(self):
        import build
        self.assertEqual(set(build.CORE_FIELDS), deploy.CORE_FIELDS)
        self.assertEqual(set(build.DETAIL_FIELDS) | {"related"}, deploy.DETAIL_FIELDS)

    def edit(self, rel, change):
        p = self.w / "build" / rel
        obj = json.loads(p.read_text(encoding="utf-8"))
        change(obj)
        p.write_text(json.dumps(obj), encoding="utf-8")

    def test_extra_detail_field_stops(self):
        shard = next(p for p in (self.w / "build" / self.version / "details").glob("*.json")
                     if json.loads(p.read_text(encoding="utf-8")))
        self.edit(f"{self.version}/details/{shard.name}",
                  lambda o: next(iter(o.values())).__setitem__("reviewer", "A Fan"))
        with self.assertRaises(Abort) as e:
            deploy.check_data(self.version)
        self.assertIn("reviewer", str(e.exception))

    def test_extra_core_or_home_field_stops(self):
        self.edit(f"{self.version}/core.json", lambda o: o["fields"].append("reviewText"))
        with self.assertRaises(Abort):
            deploy.check_data(self.version)

    def test_empty_build_stops(self):
        """Review K5: a build with no artists is never published."""
        self.edit(f"{self.version}/core.json", lambda o: o.__setitem__("rows", []))
        with self.assertRaises(Abort) as e:
            deploy.check_data(self.version)
        self.assertIn("no artists", str(e.exception))

    def test_extra_fresh_field_stops(self):
        self.edit("home.json", lambda o: o["fresh"]["fields"].append("reviewText"))
        with self.assertRaises(Abort) as e:
            deploy.check_data(self.version)
        self.assertIn("home.json fresh", str(e.exception))

    def test_extra_home_field_stops(self):
        self.edit("home.json", lambda o: o.__setitem__("reviews", []))
        with self.assertRaises(Abort):
            deploy.check_data(self.version)


class PrivacyTest(DeployCase):
    """check_privacy (review S5): fans' IDs, review IDs and review text never reach the
    published files, whatever field they hide in, and stubs are always artists."""
    LONG = ("This one has been on repeat all week, the second chorus lifts the whole song "
            "and the bass line sits just right under the vocal.")

    def edit(self, rel, change, folder="build"):
        p = self.w / folder / rel
        obj = json.loads(p.read_text(encoding="utf-8"))
        change(obj)
        p.write_text(json.dumps(obj), encoding="utf-8")

    def detail(self, change):
        """Change the first artist's entry in the first non-empty detail shard."""
        shard = next(p for p in sorted((self.w / "build" / self.version / "details").glob("*.json"))
                     if json.loads(p.read_text(encoding="utf-8")))
        self.edit(f"{self.version}/details/{shard.name}", lambda o: change(next(iter(o.values()))))

    def add_fan_review(self, body):
        """A fan review with `body` on moss-arcade's raw page."""
        self.edit("artists/moss-arcade.json", lambda o: o["pageProps"]["reviewsOnArtist"]["reviews"].append(
            fx.review(f"r-long-{len(body)}", 3, "t-ma-1", body=body)), folder="raw")

    def refused(self, what):
        with self.assertRaises(Abort) as e:
            deploy.check_privacy(self.version)
        self.assertIn(what, str(e.exception))
        return str(e.exception)

    def test_fixture_build_passes(self):
        deploy.check_privacy(self.version)

    def markers(self):
        return deploy.private_markers(self.w / "raw")

    def test_fan_id_anywhere_stops(self):
        fan_id = sorted(self.markers()["fan_ids"])[0]
        self.edit("home.json", lambda o: o["names"].append(["x", fan_id, "Brisbane"]))
        msg = self.refused("fan or review IDs")
        self.assertIn("home.json", msg)
        self.assertNotIn(fan_id, msg)  # shown cut short, not in full

    def test_review_id_as_a_key_stops(self):
        m = self.markers()
        review_id = sorted(m["ids"] - m["fan_ids"])[0]
        self.detail(lambda d: d.__setitem__("links", {review_id: "https://example.com"}))
        self.refused("fan or review IDs")

    def test_whole_review_text_stops(self):
        self.add_fan_review(self.LONG)
        self.detail(lambda d: d.__setitem__("soundsLike", [self.LONG]))
        self.refused("review text")

    def test_an_excerpt_of_review_text_stops(self):
        """Any 60-character run, whatever the case and spacing, inside a longer string."""
        self.add_fan_review(self.LONG)
        excerpt = self.LONG[23:90].upper().replace(" ", "  ")
        self.detail(lambda d: d.__setitem__("summary", "Our story: " + excerpt + " and more."))
        self.refused("review text")

    def test_short_reviews_and_shared_urls_pass(self):
        """Short reviews are ordinary words, and URLs aren't review text."""
        url = "https://www.abc.net.au/triplejunearthed/artist/moss-arcade"
        self.add_fan_review("love it")
        self.add_fan_review(f"check out {url} now")
        self.detail(lambda d: d.__setitem__("summary", f"love it. Listen at {url} today"))
        deploy.check_privacy(self.version)

    def test_artist_own_summary_may_share_text_with_a_review(self):
        """A bio quoting a review (or a fan quoting the bio) is the artist's own words."""
        own = "We are a band. " + self.LONG
        self.add_fan_review(self.LONG)
        self.edit("artists/moss-arcade.json",
                  lambda o: o["pageProps"]["profile"].__setitem__("summary", own), folder="raw")
        published = " ".join(own.split())[:deploy.SUMMARY_CHARS]
        self.detail(lambda d: d.__setitem__("summary", published))
        deploy.check_privacy(self.version)
        # The same text as anyone else's summary, or changed, is still caught.
        self.detail(lambda d: d.__setitem__("summary", published + " Extra."))
        self.refused("review text")

    def test_stub_never_seen_as_an_artist_stops(self):
        self.edit("home.json", lambda o: o["stubs"].__setitem__("only-a-fan", "A Fan"))
        msg = self.refused("linked-only artists not seen as artists")
        self.assertIn("only-a-fan", msg)

    def test_no_raw_files_stops(self):
        shutil.rmtree(self.w / "raw" / "artists")
        self.refused("no raw artist files")

    def test_assemble_runs_the_check(self):
        self.edit("home.json", lambda o: o["stubs"].__setitem__("only-a-fan", "A Fan"))
        with self.assertRaises(Abort):
            self.assemble()
        self.assertFalse((self.w / "dist").exists())


class DescribeTest(unittest.TestCase):
    def test_full(self):
        a = {"genres": ["Indie", "Rock"], "region": "Brisbane", "state": "QLD",
             "tags": ["indie", "jangle pop", "shoegaze", "fuzz", "lo fi", "surf"]}
        self.assertEqual(deploy.describe(a, ["Alpha", "Beta", "Gamma", "Delta"]),
                         "Indie / Rock artist from Brisbane, QLD. Tagged jangle pop, shoegaze, fuzz, lo fi. "
                         "Sounds like Alpha, Beta and Gamma. Find more new local music on Dirtpile.")

    def test_sparse(self):
        self.assertEqual(deploy.describe({"genres": [], "region": "", "state": None, "tags": []}, ["Alpha"]),
                         "Artist on triple j Unearthed. Sounds like Alpha. Find more new local music on Dirtpile.")


class Recorder:
    """Stands in for subprocess.run; answers the "have this version?" probe."""

    def __init__(self, have=False):
        self.cmds = []
        self.have = have

    answer = None  # cmd -> captured output, if set

    def __call__(self, cmd, capture_output=False, text=False):
        self.cmds.append(cmd)
        out = ("have" if self.have else "need") + "\n" if capture_output else ""
        if capture_output and self.answer:
            out = self.answer(cmd)
        return mock.Mock(returncode=0, stdout=out, stderr="")


class UploadTest(DeployCase):
    def upload(self, have=False, remote="public_html/site", host="user@host", version="built"):
        built, names = self.assemble()
        version = built if version == "built" else version
        rec = Recorder(have)
        self.rec = rec
        with mock.patch.object(deploy.shutil, "which", side_effect=lambda n: n), \
                mock.patch.object(deploy.subprocess, "run", rec), contextlib.redirect_stdout(io.StringIO()):
            deploy.upload(host, remote, version, names)
        return rec.cmds, version, names

    def assert_refused(self, **kw):
        """The upload stops before running ssh or scp at all."""
        with self.assertRaises(Abort) as e:
            self.upload(**kw)
        self.assertEqual(self.rec.cmds, [], kw)
        self.assertIn("Not uploading", str(e.exception))

    def test_order_never_shows_a_half_published_site(self):
        cmds, version, names = self.upload()
        flat = [" ".join(c) for c in cmds]
        idx = lambda pat: next(i for i, c in enumerate(flat) if re.search(pat, c))
        data_part = idx(rf"scp -r -q .*{version} user@host:public_html/site/data/build/{version}\.part")
        data_mv = idx(rf"mv public_html/site/data/build/{version}\.part")
        hashed = idx(re.escape(names["style.css"]))
        modules = idx(r"scp -r -q .*js user@host:public_html/site/$")
        self.assertEqual(flat[modules + 1], "ssh user@host chmod -R u=rwX,go=rX public_html/site/js")
        swap = idx(r"mv public_html/site/data/build/home\.json\.part .* && mv public_html/site/index\.html\.part")
        pages = idx(r"scp -q .*artist\.tar user@host:public_html/site/artist\.tar\.part$")
        unpack = idx(r"tar -xf public_html/site/artist\.tar\.part -C public_html/site/artist\.part")
        self.assertIn("chmod -R u=rwX,go=rX public_html/site/artist.part", flat[unpack])
        self.assertLess(modules, pages)  # the artist pages load this deploy's code
        self.assertLess(pages, unpack)
        self.assertLess(unpack, swap)
        manifest = idx(r"scp -q .*cards\.txt user@host:public_html/site/cards\.txt\.part$")
        new_cards = idx(r"scp -q .*cards\.tar user@host:public_html/site/cards\.tar\.part$")
        self.assertIn("tar -xf public_html/site/cards.tar.part -C public_html/site/cards", flat[new_cards + 1])
        self.assertLess(manifest, swap)
        self.assertLess(new_cards, pages)  # an artist page never points at an image not there yet
        prune = "(cd public_html/site/cards && ls | grep -vxF -f ../cards.txt.part | xargs -r rm -f --)"
        self.assertIn(prune, flat[swap])
        self.assertLess(flat[swap].index("mv public_html/site/artist.part public_html/site/artist"),
                        flat[swap].index(prune))
        steps = flat[swap].split(" && ")
        self.assertLess(steps.index("mv public_html/site/index.html.part public_html/site/index.html"),
                        steps.index("mv public_html/site/artist.part public_html/site/artist"))
        self.assertLess(data_part, data_mv)
        self.assertLess(data_mv, hashed)
        self.assertLess(hashed, swap)
        self.assertLess(modules, swap)
        group_pages = idx(r"scp -q .*pages\.tar user@host:public_html/site/pages\.tar\.part$")
        self.assertIn("tar -xf public_html/site/pages.tar.part -C public_html/site/pages.part", flat[group_pages + 1])
        self.assertLess(new_cards, group_pages)
        self.assertLess(group_pages, swap)
        self.assertLess(steps.index("mv public_html/site/index.html.part public_html/site/index.html"),
                        steps.index("mv public_html/site/pages.part public_html/site/pages"))
        self.assertLess(flat[swap].index("mv public_html/site/pages.part public_html/site/pages"),
                        flat[swap].index(prune))
        self.assertIn(f"head -n -{deploy.KEEP_VERSIONS}", flat[swap])
        self.assertIn("-path 'public_html/site/fonts/*.woff2'", flat[swap])  # old hashed fonts go too
        if names.get("fonts/syne-latin.woff2"):
            self.assertLess(idx(r"scp -r -q .*fonts user@host:public_html/site/$"), swap)
        self.assertTrue(all(c[0] in ("ssh", "scp") for c in cmds))

    def test_leftover_part_folder_is_cleared_before_uploading(self):
        """An interrupted upload leaves <version>.part: it goes before the new copy."""
        cmds, version, _ = self.upload()
        flat = [" ".join(c) for c in cmds]
        part = f"ssh user@host rm -rf public_html/site/data/build/{version}.part"
        clear = next(i for i, c in enumerate(flat) if c == part)
        copy = next(i for i, c in enumerate(flat) if c.startswith("scp -r -q") and c.endswith(f"{version}.part"))
        self.assertLess(clear, copy)

    def test_fonts_are_uploaded_and_made_readable(self):
        cmds, _, names = self.upload()
        flat = [" ".join(c) for c in cmds]
        self.assertTrue(any(n.startswith("fonts/") for n in names), "the site has self-hosted fonts")
        copy = next(i for i, c in enumerate(flat) if re.search(r"^scp -r -q .*fonts user@host:public_html/site/$", c))
        self.assertEqual(flat[copy + 1], "ssh user@host chmod -R u=rwX,go=rX public_html/site/fonts")

    def test_cleanup_only_removes_week_old_hashed_files(self):
        """The cleanup runs find -delete on the host: it must never reach the live page,
        .htaccess, data or files from this deploy."""
        cmds, _, _ = self.upload()
        steps = next(" ".join(c) for c in cmds if "-delete" in " ".join(c)).split(" && ")
        find = next(p for p in steps if "-delete" in p)
        self.assertIn("-maxdepth 2 -type f", find)
        self.assertIn("-mtime +7 -delete", find)
        patterns = re.findall(r"-(?:name|path) '([^']+)'", find)
        self.assertEqual(patterns, ["app.*.js", "style.*.css", "public_html/site/fonts/*.woff2"])
        # Module folders: only those under js/, never the one this deploy uses.
        _, _, names = self.upload()
        old = next(p for p in steps if p.startswith("find public_html/site/js "))
        self.assertEqual(old, f"find public_html/site/js -mindepth 1 -maxdepth 1 -type d "
                              f"! -name {names['js'][3:]} -mtime +7 -exec rm -rf {{}} +")
        # Data folders: never the newest two, and others only a week after retiring.
        data = next(p for p in steps if p.startswith("(ls -d [0-9]*T[0-9]*"))
        self.assertEqual(data, "(ls -d [0-9]*T[0-9]* 2>/dev/null | sort | head -n -2 | "
                               "xargs -r -I % find % -maxdepth 0 -mtime +7 -exec rm -rf {} +)")

    def test_live_files_are_retired_before_the_swap(self):
        """Pages are cached for up to a day: what the live page uses is marked as changed
        now, before the new page goes in, so the cleanup keeps it a week from today."""
        cmds, _, _ = self.upload()
        swap = next(c[2] for c in cmds if "mv public_html/site/index.html.part" in " ".join(c))
        retire = deploy.retire_live("public_html/site")
        self.assertTrue(swap.startswith(retire + " && "))  # first, before the new page goes in
        self.assertIn("touch -c", retire)  # never creates what's missing
        for ref in ("js/0123456789", "style.0123456789.css", "data/build/20261221T111604"):
            self.assertRegex(ref, deploy.LIVE_REFS)

    def test_existing_data_folder_gets_its_home_json(self):
        """A data folder uploaded before pages pinned the version lacks the home.json the
        new page loads: it goes in before the page does."""
        cmds, version, _ = self.upload(have=True)
        flat = [" ".join(c) for c in cmds]
        copy = next(i for i, c in enumerate(flat) if c.endswith(f"user@host:public_html/site/data/build/{version}/"))
        self.assertIn(f"{version}{os.sep}home.json ", flat[copy])
        swap = next(i for i, c in enumerate(flat) if "mv public_html/site/index.html.part" in c)
        self.assertLess(copy, swap)

    def test_only_cards_the_host_lacks_are_uploaded(self):
        _, names = self.assemble()
        have = sorted(names["cards"].values())[:-2]
        rec = Recorder()
        rec.answer = lambda cmd: "\n".join(have) + "\n" if cmd[-1].endswith("ls public_html/site/cards") else "need\n"
        with mock.patch.object(deploy.shutil, "which", side_effect=lambda n: n), \
                mock.patch.object(deploy.subprocess, "run", rec), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(deploy.tarfile, "open", wraps=deploy.tarfile.open) as tar_open:
            sent = []
            real_add = deploy.tarfile.TarFile.add

            def spy(self, path, arcname=None, *a, **k):
                sent.append((Path(self.name).name, arcname))
                return real_add(self, path, arcname, *a, **k)
            with mock.patch.object(deploy.tarfile.TarFile, "add", spy):
                deploy.upload("user@host", "public_html/site", self.version, names)
        self.assertTrue(tar_open.called)
        self.assertEqual(sorted(a for t, a in sent if t == "cards.tar"), sorted(names["cards"].values())[-2:])

    def test_cards_message_tells_changed_from_new(self):
        folder = deploy.DIST / "cards"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("a.2222222222.png", "-b.2222222222.png"):
            (folder / name).write_bytes(b"x" * 1024 * 1024)
        have = {"a.1111111111.png", "c.1111111111.png"}
        self.assertEqual(deploy.cards_message(["a.2222222222.png", "-b.2222222222.png"], have, 3),
                         "share cards: uploading 2 of 3 (2.0 MB): 1 changed, 1 new; 1 already on the host")
        self.assertEqual(deploy.cards_message([], have, 3),
                         "share cards: uploading 0 of 3 (0.0 MB): 0 changed, 0 new; 3 already on the host")

    def test_existing_data_folder_is_not_reuploaded(self):
        cmds, version, _ = self.upload(have=True)
        self.assertFalse(any(f"{version}.part" in " ".join(c) for c in cmds))

    def test_remote_folder_is_checked(self):
        """Review S4: the folder goes unquoted into rm -rf and find -delete on the host."""
        for bad in ("public_html; rm -rf ~", "a b", "$(x)", "..", "public_html/../..", ".", "",
                    "/home/u/public_html", "~/public_html", "~", "-rf", "a//b", "a/./b", "public_html/*"):
            self.assert_refused(remote=bad)

    def test_host_is_checked(self):
        """A destination starting with "-" would be read by ssh as an option."""
        for bad in ("-oProxyCommand=calc", "user@host; rm -rf ~", "user host", "", None, "@host",
                    "user@-host", "user@host:dir"):
            self.assert_refused(host=bad)

    def test_version_is_checked(self):
        """The version names the folder that rm -rf and mv work on."""
        for bad in ("../..", "20261220T101500; rm -rf ~", "", "2026-12-20", "20261220T101500/..", None):
            self.assert_refused(version=bad)

    def test_modules_folder_is_checked(self):
        """The folder name goes unquoted into find ... -exec rm -rf on the host."""
        for bad in ("js/../..", "js/abc", "js/0123456789; rm -rf ~", "0123456789", "js/0123456789/", None):
            with self.assertRaises(Abort):
                deploy.check_upload_inputs("user@host", "public_html/site", "20261220T101500", bad)

    def test_ordinary_inputs_pass(self):
        for host in ("user@example.com", "jo.smith@host-1.example.com", "dirtpile", "u_1@10.0.0.5"):
            for remote in ("public_html/site", "public_html", "sites/dirtpile.v2"):
                deploy.check_upload_inputs(host, remote, "20261220T101500")

    def test_a_failed_command_stops_the_upload(self):
        """A failed ssh or scp step stops there, before anything later goes live."""
        built, names = self.assemble()
        calls = []

        def fail_on_scp(cmd, capture_output=False, text=False):
            calls.append(cmd)
            failed = cmd[0] == "scp"
            return mock.Mock(returncode=1 if failed else 0, stdout="need\n",
                             stderr="Permission denied" if failed else "")

        with mock.patch.object(deploy.shutil, "which", side_effect=lambda n: n), \
                mock.patch.object(deploy.subprocess, "run", fail_on_scp), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(Abort) as e:
            deploy.upload("user@host", "public_html/site", built, names)
        self.assertIn("failed (1)", str(e.exception))
        self.assertEqual(calls[-1][0], "scp")  # nothing ran after it
        self.assertFalse(any("mv" in " ".join(c) for c in calls))

    def test_missing_ssh_says_how_to_get_it(self):
        built, names = self.assemble()
        with mock.patch.object(deploy.shutil, "which", return_value=None), \
                mock.patch.object(deploy.subprocess, "run") as run, self.assertRaises(Abort) as e:
            deploy.upload("user@host", "public_html/site", built, names)
        self.assertIn("OpenSSH", str(e.exception))
        run.assert_not_called()

    def test_main_uploads_with_host_and_folder(self):
        with mock.patch("sys.argv", ["deploy.py", "--upload", "--host", "user@host", "--dir", "public_html/site/"]), \
                mock.patch.object(deploy, "assemble", return_value=("20261220T101500", {})), \
                mock.patch.object(deploy, "upload") as up:
            deploy.main()
        up.assert_called_once_with("user@host", "public_html/site", "20261220T101500", {})

    def test_main_does_not_upload_without_the_flag(self):
        with mock.patch("sys.argv", ["deploy.py"]), mock.patch.object(deploy, "upload") as up, \
                contextlib.redirect_stdout(io.StringIO()):
            deploy.main()
        up.assert_not_called()

    def test_upload_needs_a_folder(self):
        """No default: a wrong guess would publish into some other folder on the host."""
        with mock.patch("sys.argv", ["deploy.py", "--upload", "--host", "user@host"]), \
                mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(deploy, "assemble", return_value=("20261220T101500", {})), \
                mock.patch.object(deploy, "upload") as up, contextlib.redirect_stdout(io.StringIO()):
            os.environ.pop("DIRTPILE_DIR", None)
            with self.assertRaises(SystemExit) as e:
                deploy.main()
        self.assertIn("DIRTPILE_DIR", str(e.exception))
        up.assert_not_called()

    def test_upload_needs_a_host(self):
        with mock.patch("sys.argv", ["deploy.py", "--upload"]), mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(deploy, "upload") as up, contextlib.redirect_stdout(io.StringIO()):
            os.environ.pop("DIRTPILE_SSH", None)
            with self.assertRaises(SystemExit):
                deploy.main()
        up.assert_not_called()


class HostingTest(unittest.TestCase):
    def test_htaccess_keeps_data_404s_and_clean_urls(self):
        ht = (ROOT / "hosting" / ".htaccess").read_text(encoding="utf-8")
        self.assertIn("RewriteCond %{REQUEST_URI} !^/data/", ht)
        self.assertIn("RewriteRule ^ index.html [L]", ht)
        # An artist's own page first, for the slugs deploy.py writes pages for.
        self.assertLess(ht.index("RewriteRule ^artist/[a-z0-9-]+$ $0.html [L]"), ht.index("RewriteRule ^ index.html"))
        self.assertEqual(deploy.SLUG_RE.pattern, "[a-z0-9-]+")
        # Pages for an hour, then a day more while checking; never as immutable.
        self.assertIn('<FilesMatch "\\.html$">\n    Header set Cache-Control '
                      '"public, max-age=3600, stale-while-revalidate=86400"', ht)
        self.assertIn("<If \"%{REQUEST_URI} == '/data/build/home.json'\">\n"
                      "    Header set Cache-Control \"no-cache\"", ht)

    def test_htaccess_redirects_the_old_address(self):
        ht = (ROOT / "hosting" / ".htaccess").read_text(encoding="utf-8")
        rule = ("RewriteCond %{HTTP_HOST} ^topsoil\\. [NC]\n"
                "  RewriteCond %{REQUEST_URI} !^/(data|\\.well-known)/\n"
                f"  RewriteRule ^ {deploy.SITE_URL}%{{REQUEST_URI}} [L,R=301]")
        self.assertIn(rule, ht)
        # Before the others: one hop from http://, and before paths are rewritten to files.
        self.assertEqual(ht.index("RewriteCond"), ht.index(rule))

    def test_htaccess_serves_precompressed_data(self):
        ht = (ROOT / "hosting" / ".htaccess").read_text(encoding="utf-8")
        rule = "RewriteRule ^data/build/\\d{8}T\\d{6}/.+\\.json$ $0.gz [L]"
        self.assertIn("RewriteCond %{HTTP:Accept-Encoding} gzip\n"
                      "  RewriteCond %{REQUEST_FILENAME}.gz -f\n  " + rule, ht)
        self.assertIn("RewriteRule \\.json\\.gz$ - [T=application/json,E=no-gzip:1]", ht)
        self.assertLess(ht.index(rule), ht.index("RewriteRule ^ index.html"))
        self.assertIn('<FilesMatch "\\.json\\.gz$">\n    Header set Content-Encoding gzip', ht)

    def test_csp_allows_no_inline_or_foreign_script(self):
        """Review S2: script only from the site itself, so a missed escape can't run code."""
        csp = dict((d.split()[0], d.split()[1:]) for d in serve.host_csp().split(";") if d.strip())
        self.assertEqual(csp["default-src"], ["'none'"])
        self.assertEqual(csp["script-src"], ["'self'"])
        self.assertEqual(csp["frame-ancestors"], ["'none'"])
        self.assertEqual(csp["base-uri"], ["'none'"])
        self.assertNotIn("'unsafe-inline'", csp["style-src"])  # only style attributes get it

    def test_hsts_covers_this_host_for_a_year(self):
        """Review S2: HSTS once the certificate was on, for this host only (no preload)."""
        ht = (ROOT / "hosting" / ".htaccess").read_text(encoding="utf-8")
        m = re.search(r'^\s*Header always set Strict-Transport-Security "([^"]+)"', ht, re.M)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "max-age=31536000")
        self.assertIn("RewriteRule ^ https://%{HTTP_HOST}%{REQUEST_URI} [L,R=301]", ht)

    def test_csp_allows_no_other_hosts(self):
        """Fonts are self-hosted: the page loads nothing from Google or anywhere else."""
        csp = serve.host_csp()
        allowed = {"'self'", "'none'", "'unsafe-inline'", "data:"}
        for d in csp.split(";"):
            if d.strip():
                self.assertLessEqual(set(d.split()[1:]), allowed, d)
        self.assertNotIn("google", csp.lower())


class SiteFontsTest(unittest.TestCase):
    """The self-hosted fonts style.css asks for are in site/fonts/, with their licences."""

    def test_fonts_and_licences_are_there(self):
        css = (ROOT / "site" / "style.css").read_text(encoding="utf-8")
        wanted = set(re.findall(r'url\("/fonts/([\w.-]+\.woff2)"\)', css))
        self.assertEqual(wanted, set(FONTS))
        for name in wanted:
            data = (ROOT / "site" / "fonts" / name).read_bytes()
            self.assertEqual(data[:4], b"wOF2", name)
        for lic in ("OFL-Syne.txt", "OFL-DMSans.txt"):
            self.assertIn("SIL OPEN FONT LICENSE", (ROOT / "site" / "fonts" / lic).read_text(encoding="utf-8"))
        self.assertEqual(css.count("font-display: swap"), len(FONTS))
        # Each family covers macrons (Marble Bār) through its Latin Extended file.
        for family, ext in (("Syne", "syne-latin-ext"), ('"DM Sans"', "dm-sans-latin-ext")):
            rule = re.search(rf'font-family: {family};[^}}]*/fonts/{ext}\.woff2[^}}]*}}', css)
            self.assertTrue(rule, ext)
            self.assertIn("U+0100-02BA", rule.group(0))

    def test_page_loads_nothing_from_google(self):
        page = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("googleapis", page)
        self.assertNotIn("gstatic", page)


if __name__ == "__main__":
    unittest.main()
