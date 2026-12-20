"""report.py: the sample report describes the data without copying anyone's reviews."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import report
from tests import fixtures as fx


class ReportTest(unittest.TestCase):
    def test_no_review_text_names_or_ids(self):
        """Review S8: reviewers are mostly members of the public (CLAUDE.md, Data handling)."""
        body = "A one-off review body that must never be copied into the report."
        with tempfile.TemporaryDirectory() as d:
            fx.write_raw(d)
            raw = Path(d) / "data" / "raw"
            p = raw / "artists" / "moss-arcade.json"
            rec = json.loads(p.read_text(encoding="utf-8"))
            rec["pageProps"]["reviewsOnArtist"]["reviews"].insert(0, fx.review("r-secret", 1, "t-ma-1", body=body))
            p.write_text(json.dumps(rec), encoding="utf-8")
            out = Path(d) / "report.md"
            with contextlib.redirect_stdout(io.StringIO()):
                report.main(["--raw", str(raw), "--out", str(out)])
            text = out.read_text(encoding="utf-8")
        self.assertIn("Review object keys", text)
        self.assertIn("Reviewer types", text)
        for secret in (body, "Lovely.", "Test Listener", "u-fan-", "r-secret"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
