"""common.py: paths, slugs, times, saved files and record lookups every script shares."""
import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import common
from tests.test_page_data import SlugTest


class WriteJsonTest(unittest.TestCase):
    def test_writes_utf8_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a" / "b.json"
            common.write_json(p, {"name": "Reneé", "n": 1})
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"name": "Reneé", "n": 1})
            self.assertEqual([x.name for x in p.parent.iterdir()], ["b.json"])

    def test_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.json"
            common.write_json(p, [1])
            common.write_json(p, [2])
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), [2])


class ReadJsonTest(unittest.TestCase):
    """Review C7: one shared reader for saved files."""
    BAD = (b'{"cut short', b"\xff\xfe\x00\x01", b"not json", b"[1, 2]", b"")

    def test_bad_files_raise_one_error_naming_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            for i, body in enumerate(self.BAD):
                p = Path(d) / f"{i}.json"
                p.write_bytes(body)
                with self.assertRaises(common.RawFileError) as e:
                    common.read_json(p)
                self.assertIn(str(p), str(e.exception))
            with self.assertRaises(common.RawFileError):
                common.read_json(Path(d) / "missing.json")

    def test_iter_json_reports_and_skips_bad_files(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i, body in enumerate((b'{"a": 1}',) + self.BAD + (b'{"b": 2}',)):
                paths.append(Path(d) / f"{i}.json")
                paths[-1].write_bytes(body)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                got = list(common.iter_json(paths))
        self.assertEqual([data for _, data in got], [{"a": 1}, {"b": 2}])
        self.assertEqual(out.getvalue().count("skipping unreadable"), len(self.BAD))


class SlugCheckTest(unittest.TestCase):
    HOSTILE = SlugTest.HOSTILE

    def test_valid_slugs(self):
        for s in ("moss-arcade", "a", "-brycen9", "zz-top-99", "x" * 100):
            self.assertTrue(common.is_slug(s), s)
            self.assertEqual(common.check_slug(s), s)

    def test_anything_else_is_rejected(self):
        for s in self.HOSTILE:
            self.assertFalse(common.is_slug(s), s)
            with self.assertRaises(ValueError):
                common.check_slug(s)


class TextAndTimeTest(unittest.TestCase):
    def test_split_list(self):
        self.assertEqual(common.split_list("a, b;c / d|e\n f,, "), ["a", "b", "c", "d", "e", "f"])
        self.assertEqual(common.split_list([{"name": "x"}, "y"]), ["x", "y"])
        self.assertEqual(common.split_list(None), [])
        self.assertEqual(common.split_list("Members: Jo, Sam"), ["Members: Jo", "Sam"])

    def test_parse_time(self):
        for junk in (None, "", "soon", 42, "2026-13-45"):
            self.assertIsNone(common.parse_time(junk))
        self.assertEqual(common.parse_time("2026-12-01T00:00:00Z"), datetime(2026, 12, 1, tzinfo=timezone.utc))
        # No timezone: UTC, so it compares with times that have one (review C10).
        self.assertEqual(common.parse_time("2026-12-01"), datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertLess(common.parse_time("2026-12-01T09:00:00"), common.parse_time("2026-12-01T10:00:00+00:00"))

    def test_stamp_is_a_file_name_for_now(self):
        self.assertRegex(common.stamp(), r"^\d{8}T\d{6}Z$")
        self.assertTrue(common.now_iso().endswith("+00:00"))


class RecordTest(unittest.TestCase):
    REC = {"pageProps": {"profile": {"slug": "a"},
                         "reviewsOnArtist": {"reviews": [{"id": 1}, {"id": 2}], "pagination": {"total": 9}},
                         "reviewsByUser": {"reviews": [{"id": 3}]}}}

    def test_lookups(self):
        self.assertEqual(common.profile(self.REC), {"slug": "a"})
        self.assertEqual([r["id"] for r in common.reviews(self.REC)], [1, 2])
        self.assertEqual([r["id"] for r in common.reviews(self.REC, "reviewsByUser")], [3])
        self.assertEqual(common.review_total(self.REC), 9)
        self.assertEqual(common.review_total(self.REC, "reviewsByUser"), 1)  # no total: those shown

    def test_missing_parts_are_empty(self):
        for rec in (None, {}, {"pageProps": None}, {"pageProps": {"profile": None, "reviewsOnArtist": None}}):
            self.assertEqual(common.profile(rec), {})
            self.assertEqual(common.reviews(rec), [])
            self.assertEqual(common.review_total(rec), 0)

    def test_paths_are_the_project_folder(self):
        self.assertTrue((common.ROOT / "common.py").exists())
        self.assertEqual(common.RAW, common.ROOT / "data" / "raw")


if __name__ == "__main__":
    unittest.main()
