"""page_data.py: reading embedded page JSON in both Next.js formats."""
import json
import unittest

import page_data as pd


def next_data_page(page_props, build_id="b1"):
    data = {"props": {"pageProps": page_props}, "buildId": build_id}
    return (f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}'
            f'</script></body></html>')


def rsc_page(*chunks, dpl="dpl-1"):
    scripts = "".join(f"<script>self.__next_f.push({json.dumps([1, c])})</script>" for c in chunks)
    return f'<html lang="en" data-dpl-id="{dpl}"><head></head><body>{scripts}</body></html>'


class NextDataTest(unittest.TestCase):
    def test_finds_props(self):
        html = next_data_page({"profile": {"slug": "moss-arcade"}, "searchConfig": {"key": "secret"}})
        props, meta = pd.extract_artist(html, "moss-arcade")
        self.assertEqual(meta, {"format": "next_data", "buildId": "b1"})
        self.assertEqual(props["profile"]["slug"], "moss-arcade")
        self.assertNotIn("searchConfig", pd.clean_page_props(props))

    def test_wrong_artist_is_an_error(self):
        html = next_data_page({"profile": {"slug": "someone-else"}})
        with self.assertRaises(pd.PageFormatError):
            pd.extract_artist(html, "moss-arcade")


class RscTest(unittest.TestCase):
    def test_resolves_refs_across_chunks_and_text_rows(self):
        # Row 3 is a text row (read by byte length, no newline after it); row 2 follows it.
        text = "héllo"  # 6 bytes in UTF-8
        payload = ('0:["$","$L1",null,{"profile":"$4","reviewsOnArtist":{"reviews":[]}}]\n'
                   f'3:T{len(text.encode()):x},{text}'
                   '2:{"x":1}\n'
                   '4:{"slug":"moss-arcade","price":"$$5","when":"$D2026"}\n')
        html = rsc_page(payload[:30], payload[30:])
        props, meta = pd.extract_artist(html, "moss-arcade")
        self.assertEqual(meta, {"format": "rsc", "deploymentId": "dpl-1"})
        self.assertEqual(props["profile"], {"slug": "moss-arcade", "price": "$5", "when": "$D2026"})
        rows = pd.flight_rows(payload)
        self.assertEqual(rows["3"], "T" + text)
        self.assertEqual(rows["2"], '{"x":1}')

    def test_episode_tracklist_must_have_items(self):
        good = rsc_page('0:{"documentProps":{"tracklistPrepared":{"items":[]}}}\n')
        self.assertIn("documentProps", pd.extract_episode(good)[0])
        bad = rsc_page('0:{"documentProps":{"tracklistPrepared":{"items":null}}}\n')
        with self.assertRaises(pd.PageFormatError):
            pd.extract_episode(bad)

    def test_malformed_rows_are_skipped(self):
        """A row that isn't JSON and a text row cut short, neither needed by the artist's
        data: the rest of the page still reads."""
        payload = ('zz{{{ not a row\n'
                   '0:{"profile":{"slug":"moss-arcade","tracks":[]}}\n'
                   '5:{not json\n'
                   '3:T20,cut sho')
        props, _ = pd.extract_artist(rsc_page(payload), "moss-arcade")
        self.assertEqual(props["profile"], {"slug": "moss-arcade", "tracks": []})

    # An artist page in four chunks, one row each: element, profile, reviews, tracks.
    ROWS = ('0:["$","$L1",null,{"profile":"$4","reviewsOnArtist":"$5"}]\n',
            '4:{"slug":"moss-arcade","tracks":"$6"}\n',
            '5:{"reviews":[{"id":"r1"}]}\n',
            '6:[{"title":"Low Tide"}]\n')
    WHOLE = {"profile": {"slug": "moss-arcade", "tracks": [{"title": "Low Tide"}]},
             "reviewsOnArtist": {"reviews": [{"id": "r1"}]}}

    def test_script_tags_in_any_form_browsers_accept(self):
        page = rsc_page(*self.ROWS)
        for old, new in (("script", "SCRIPT"), ("</script>", "</script >"), ("</script>", "</script\n x>"),
                         ("<script>", '<script nonce="n">'), ("<body>", "<body><script>other()</script>")):
            with self.subTest(new):
                html = page.replace(old, new)
                self.assertNotEqual(html, page)
                self.assertEqual(pd.extract_artist(html, "moss-arcade")[0], self.WHOLE)

    def test_half_read_page_is_an_error(self):
        """Whichever piece is lost, the page fails rather than being saved with "$6" for
        its tracks; the crawler then counts it as failed and keeps the old record."""
        for lost in range(len(self.ROWS)):
            with self.subTest(lost=lost), self.assertRaises(pd.PageFormatError):
                pd.extract_artist(rsc_page(*self.ROWS[:lost], *self.ROWS[lost + 1:]), "moss-arcade")
        whole = rsc_page(*self.ROWS)
        with self.assertRaises(pd.PageFormatError):  # cut off part way
            pd.extract_artist(whole[:whole.index("Low Tide")], "moss-arcade")
        with self.assertRaises(pd.PageFormatError) as e:  # the row came, but not all of it
            pd.extract_artist(rsc_page(*self.ROWS[:3], '6:[{"title":"Lo'), "moss-arcade")
        self.assertIn("rows 6", str(e.exception))

    def test_only_real_references_count_as_missing(self):
        """A song called "$25" arrives as "$$25"; components, dates and text rows aren't
        JSON rows; and config that is never saved can't fail a page."""
        payload = ('0:{"profile":{"slug":"moss-arcade","title":"$$25","a":"$undefined","b":"$L99","c":"$D2026",'
                   '"d":"$7"},"searchConfig":"$98"}\n7:T2,hi')
        rows = pd.flight_rows(payload)
        props, _ = pd.find_props(rsc_page(payload), "profile")
        self.assertEqual(props["profile"]["title"], "$25")
        self.assertEqual(pd.missing_rows({"a": "$98", "b": ["$@97"]}, rows, pd.parse_rows(rows)), {"97", "98"})
        self.assertEqual(pd.missing_rows("$1", {"1": '"$1"'}, {"1": "$1"}), set())  # a cycle ends

    def test_ref_cycles_stop(self):
        parsed = {"1": "$1"}
        self.assertEqual(pd.resolve_refs("$1", parsed), "$1")


class FormatTest(unittest.TestCase):
    def test_unknown_page(self):
        self.assertIsNone(pd.detect_format("<html></html>"))
        with self.assertRaises(pd.PageFormatError):
            pd.find_props("<html></html>", "profile")

    def test_missing_key(self):
        with self.assertRaises(pd.PageFormatError):
            pd.find_props(next_data_page({"other": 1}), "profile")


class ArtistSlugsTest(unittest.TestCase):
    def test_collects_every_kind_of_reference(self):
        obj = {"tracks": [{"artist": {"slug": "a"}}],
               "reviews": [{"reviewer": {"userType": "artist", "slug": "b"}},
                           {"reviewer": {"userType": "fan", "slug": "not-an-artist"}}],
               "body": "see https://www.abc.net.au/triplejunearthed/artist/c-d and /triplejunearthed/artist/e",
               "empty": {"artist": {"slug": ""}}}
        self.assertEqual(pd.artist_slugs(obj), {"a", "b", "c-d", "e"})


class SlugTest(unittest.TestCase):
    """Slugs become file names and URLs (review S3)."""
    HOSTILE = ("../state/crawl", "..", "a/b", "a\\b", "Moss", "x" * 101, "", "a.b", "a b", None, 7)

    def test_hostile_slugs_in_page_data_are_dropped(self):
        obj = {"tracks": [{"artist": {"slug": s}} for s in self.HOSTILE],
               "reviews": [{"reviewer": {"userType": "artist", "slug": s}} for s in self.HOSTILE],
               "ok": {"artist": {"slug": "fine"}}}
        self.assertEqual(pd.artist_slugs(obj), {"fine"})

    def test_urls_with_a_leading_hyphen_are_found(self):
        text = "https://www.abc.net.au/triplejunearthed/artist/-fig and /triplejunearthed/artist/-brycen9/"
        self.assertEqual(pd.artist_slugs({"body": text}), {"-fig", "-brycen9"})


if __name__ == "__main__":
    unittest.main()


class MalformedPageTest(unittest.TestCase):
    """Review C8: whatever a malformed page breaks, the error is PageFormatError."""

    def test_parsing_errors_are_page_format_errors(self):
        from page_data import PageFormatError, extract_artist, extract_episode, find_props
        bad_json = '<script id="__NEXT_DATA__" type="application/json">{not json</script>'
        no_page_props = '<script id="__NEXT_DATA__" type="application/json">{"props": {}}</script>'
        cases = [
            (find_props, (bad_json, "profile")),
            (find_props, (no_page_props, "profile")),
            (extract_artist, (next_data_page({"profile": ["a", "list"]}), "x")),
            (extract_episode, (next_data_page({"documentProps": {"tracklistPrepared": ["a", "list"]}}),)),
            (extract_episode, (next_data_page({"documentProps": "text"}),)),
        ]
        for fn, args in cases:
            with self.assertRaises(PageFormatError, msg=f"{fn.__name__}{args!r:.80}") as e:
                fn(*args)
            if not str(e.exception).startswith(("No ", "Found ", "Episode ")):
                self.assertIsNotNone(e.exception.__cause__)
