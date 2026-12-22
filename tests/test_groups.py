"""groups.py: which places and styles get their own preview, the artists their cards list,
and the .htaccess rules that find their pages however the URL is escaped."""
import re
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import deploy
import groups
from tests import fixtures as fx
from tests import site_logic

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def route(htaccess, query):
    """Where .htaccess's explore rules send /explore?<query> (pages/<kind>/<slug>), or
    None: each RewriteRule ^explore$ with the query condition just above it, in order,
    %N filled from that condition's match (Apache's regexes here are Python's too)."""
    lines = [line.strip() for line in htaccess.splitlines()]
    for i, line in enumerate(lines):
        if line.startswith("RewriteRule ^explore$ "):
            cond = lines[i - 1].split(" ", 2)
            assert cond[:2] == ["RewriteCond", "%{QUERY_STRING}"], lines[i - 1]
            if m := re.search(cond[2], query):
                return re.sub(r"%(\d)", lambda x: m.group(int(x.group(1))), line.split()[2])
    return None


def escapes(kind, value):
    """The ways a browser can send /explore?<kind>=<value>: as the site's links make it
    (encodeURIComponent), as the filters make it (URLSearchParams), lower-case hex."""
    component = f"{kind}={urllib.parse.quote(value, safe="!*'()")}"
    form = urllib.parse.urlencode({kind: value})
    return {component, form, re.sub(r"%[0-9A-F]{2}", lambda m: m.group().lower(), component)}


def artist(slug, upload=None, buzz=0, **kw):
    return {"slug": slug, "name": slug.title(), "region": "Brisbane", "state": "QLD", "genres": ["Indie"],
            "tags": ["indie", "jangle"], "inferred": [], "latestUpload": upload, "reviewBuzz": buzz, "plays90": 0, **kw}


class ListsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        fx.build_site_data(Path(cls.tmp.name))
        cls.build = Path(cls.tmp.name) / "data" / "build"
        cls.home, cls.core = site_logic.load_build(Path(cls.tmp.name) / "data")
        with mock.patch.object(groups, "STYLE_MIN", 1):
            cls.now, cls.found = groups.from_build(cls.build, cls.home["version"])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_list_is_the_explore_pages(self):
        """Same artists, same order as /explore?<kind>=<value> (site_logic, which the render
        tests hold to the page itself)."""
        now = site_logic.parse(self.home["builtAt"])
        kinds = set()
        for g in self.found:
            query = f"{g['kind']}={urllib.parse.quote(g['value'])}"
            self.assertEqual([a["slug"] for a in g["artists"]], site_logic.expected(self.core, now, query), query)
            kinds.add((g["kind"], g["kicker"].split(" ")[0]))
        self.assertEqual(kinds, {("place", "State"), ("place", "Region"), ("style", "Style"), ("style", "Genre")})

    def test_which_groups(self):
        states = {g["value"] for g in self.found if g["kicker"] == "State"}
        self.assertEqual(states, set(self.home["states"]))
        regions = {g["value"] for g in self.found if g["kicker"].startswith("Region")}
        self.assertEqual(regions, {r["region"] for r in self.home["regions"]})
        least = min(n for _, n in self.home["styles"])
        few = [t for t, n in self.home["styles"] if n == least]
        with mock.patch.object(groups, "STYLE_MIN", least + 1):
            _, found = groups.from_build(self.build, self.home["version"])
        self.assertTrue(few)
        self.assertFalse({g["value"] for g in found} & set(few))

    def test_names_are_unique_and_fit_the_page_rule(self):
        names = [groups.name(g) for g in self.found]
        self.assertEqual(len(names), len(set(names)))
        for g in self.found:
            self.assertRegex(f"pages/{g['kind']}/{g['slug']}", r"^pages/(place|style)/[A-Za-z0-9-]+$")
            self.assertNotIn("_", g["slug"])  # card names split <kind>_<slug> from artist slugs


class RulesTest(unittest.TestCase):
    VALUES = [("place", "Brisbane"), ("place", "VIC"), ("place", "Gold Coast"), ("place", "Far North Queensland"),
              ("place", "Mid West & Wheatbelt"), ("place", "Goulburn-Murray"), ("style", "hip hop"),
              ("style", "r&b"), ("style", "alternative r&b"), ("style", "80's"), ("style", "lgbtqia+"),
              ("style", "café pop"), ("style", "a b c d e")]

    def htaccess(self, found):
        text = (ROOT / "hosting" / ".htaccess").read_text(encoding="utf-8")
        rules = "".join(line + "\n" for line in groups.special_rules(found))
        return text.replace(deploy.SPECIAL_MARK, deploy.SPECIAL_MARK + rules)

    def test_every_escape_finds_the_page(self):
        found = [{"kind": k, "value": v, "slug": groups.slug(v)[0], "words": groups.slug(v)[1]} for k, v in self.VALUES]
        ht = self.htaccess(found)
        for g in found:
            for query in escapes(g["kind"], g["value"]):
                self.assertEqual(route(ht, query), f"pages/{g['kind']}/{g['slug']}", query)

    def test_word_values_need_no_rule_of_their_own(self):
        self.assertEqual(groups.slug("Gold Coast"), ("Gold-Coast", True))
        self.assertEqual(groups.slug("r&b"), ("r-and-b", False))
        self.assertEqual(groups.slug("lgbtqia+"), ("lgbtqia-plus", False))
        self.assertIsNone(groups.slug("!!"))
        ht = self.htaccess([])
        self.assertEqual(route(ht, "style=hip+hop"), "pages/style/hip-hop")
        self.assertIsNone(route(ht, "style=r%26b"))  # no group, no rule: index.html

    def test_anything_more_in_the_query_gets_the_site_page(self):
        ht = self.htaccess([{"kind": "style", "value": "r&b", "slug": "r-and-b", "words": False}])
        for query in ("place=Brisbane&sort=upload", "sort=upload&place=Brisbane", "style=rock,pop", "style=rock%2Cpop",
                      "place=Brisbane&style=rock", "style=r%26b&mode=any", "place=", "place=Gold++Coast",
                      "other=Brisbane", "place=Brisbane%2F..%2Fx", "style=r%26bx"):
            self.assertIsNone(route(ht, query), query)


class CardTest(unittest.TestCase):
    def group(self, kind="place", value="Brisbane", artists=(), **kw):
        g = {"kind": kind, "value": value, "title": value, "kicker": "Region · QLD", "state": "QLD",
             "slug": value, "words": True, "artists": list(artists)}
        return {**g, **kw}

    def test_place_card(self):
        fresh = [artist(f"a{i}", upload="2026-11-20") for i in range(5)]
        c = groups.card_inputs(self.group(artists=fresh), NOW)
        self.assertEqual((c["kind"], c["headline"], c["label"], c["state"], c["colour"]),
                         ("group", "5 local artists", "Fresh right now", "QLD", None))
        self.assertEqual(len(c["artists"]), groups.SHOWN)
        self.assertEqual(c["artists"][0], {"slug": "a0", "name": "A0", "genres": ["Indie"], "tags": ["jangle"],
                                           "about": "Indie"})

    def test_style_card(self):
        a = artist("solo", buzz=5, region=None)
        c = groups.card_inputs(self.group("style", "shoegaze", [a], state="", kicker="Style"), NOW)
        self.assertEqual((c["headline"], c["label"], c["artists"][0]["about"]), ("1 artist", "Fresh right now", "QLD"))
        self.assertIn(c["colour"], range(groups.STYLE_COLOURS))
        self.assertEqual(c["colour"], groups.card_inputs(self.group("style", "shoegaze", [], state=""), NOW)["colour"])

    def test_label_says_latest_unless_every_artist_shown_is_fresh(self):
        artists = [artist("new", upload="2026-11-25"), artist("old", upload="2024-01-01")]
        self.assertEqual(groups.card_inputs(self.group(artists=artists), NOW)["label"], "Latest")
        self.assertEqual(groups.card_inputs(self.group(artists=[]), NOW)["label"], "Latest")

    def test_page_text(self):
        g = self.group(artists=[artist("a", upload="2026-11-25"), artist("b", upload="2026-11-25")])
        self.assertEqual(groups.describe(g, NOW), "2 artists from Brisbane, QLD on triple j Unearthed. "
                                                  "Fresh right now: A and B. Find new local music on Dirtpile.")
        self.assertEqual(groups.page_title(g), "Brisbane · Dirtpile")
        state = self.group(value="VIC", artists=[artist("old", upload="2020-01-01")])
        self.assertEqual(groups.describe(state, NOW), "1 artist from Victoria on triple j Unearthed. "
                                                      "Latest: Old. Find new local music on Dirtpile.")
        self.assertEqual(groups.page_title(state), "Victoria · Dirtpile")
        style = self.group("style", "hip hop", [], state="")
        self.assertEqual(groups.describe(style, NOW), "0 hip hop artists on triple j Unearthed. "
                                                      "Find new local music on Dirtpile.")
        self.assertEqual(groups.page_title(style), "hip hop · Dirtpile")
        self.assertEqual(groups.explore_url("place", "Gold Coast", "https://e.test"),
                         "https://e.test/explore?place=Gold%20Coast")

    def test_region_in_two_states_takes_the_first(self):
        home = {"states": {"ACT": 1, "NSW": 1}, "styles": [],
                "regions": [{"region": "Canberra", "state": "ACT"}, {"region": "Canberra", "state": "NSW"}]}
        found = groups.groups(home, [artist("c", region="Canberra", state="NSW")], NOW)
        canberra = next(g for g in found if g["value"] == "Canberra")
        self.assertEqual((canberra["kicker"], canberra["state"], len(canberra["artists"])), ("Region · ACT", "ACT", 1))

    def test_two_values_with_one_page_name_keep_the_first(self):
        home = {"states": {}, "regions": [], "styles": [["r&b", 20], ["r and b", 20]]}
        found = groups.groups(home, [], NOW)
        self.assertEqual([g["value"] for g in found], ["r&b"])


if __name__ == "__main__":
    unittest.main()
