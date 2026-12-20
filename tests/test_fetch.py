"""fetch.py: the polite fetcher's rules (delay, robots.txt, back-off) and atomic writes.
No network: urlopen, robots.txt and sleeping are all replaced."""
import contextlib
import io
import json
import tempfile
import unittest
import urllib.error
import warnings
from pathlib import Path
from unittest import mock

import fetch


def make_fetcher(allowed=True, delay=15.0):
    with mock.patch.object(fetch.urllib.robotparser.RobotFileParser, "read"):
        f = fetch.Fetcher(delay, fetch.user_agent("test"))
    f.robots.can_fetch = lambda ua, url: allowed
    return f


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code):
    return urllib.error.HTTPError("https://x", code, "err", {}, None)


class WriteJsonTest(unittest.TestCase):
    def test_writes_utf8_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a" / "b.json"
            fetch.write_json(p, {"name": "Reneé", "n": 1})
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"name": "Reneé", "n": 1})
            self.assertEqual([x.name for x in p.parent.iterdir()], ["b.json"])

    def test_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.json"
            fetch.write_json(p, [1])
            fetch.write_json(p, [2])
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), [2])


class UserAgentTest(unittest.TestCase):
    def test_names_the_crawl_rate(self):
        self.assertIn("1 req/15s", fetch.user_agent("crawl"))
        self.assertTrue(fetch.user_agent("crawl", "me@example.com").endswith("contact: me@example.com)"))


@mock.patch.object(fetch.time, "sleep")
class FetcherTest(unittest.TestCase):
    def setUp(self):
        # HTTPError objects made here have no open response to close; the fetcher's
        # retry messages are expected output.
        warnings.simplefilter("ignore", ResourceWarning)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def test_delay_below_minimum_stops(self, sleep):
        with self.assertRaises(SystemExit):
            make_fetcher(delay=5)

    def test_unreadable_robots_stops(self, sleep):
        with mock.patch.object(fetch.urllib.robotparser.RobotFileParser, "read", side_effect=OSError("down")):
            with self.assertRaises(SystemExit):
                fetch.Fetcher(15, "ua")

    def test_robots_disallow_raises_without_requesting(self, sleep):
        f = make_fetcher(allowed=False)
        with mock.patch.object(fetch.urllib.request, "urlopen") as urlopen:
            with self.assertRaises(PermissionError):
                f.get("https://www.abc.net.au/private")
        urlopen.assert_not_called()

    def test_returns_text_and_sends_user_agent(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen", return_value=Response("héllo".encode())) as u:
            self.assertEqual(f.get("https://x/1"), "héllo")
        self.assertEqual(u.call_args[0][0].get_header("User-agent"), f.user_agent)
        self.assertEqual(f.requests, 1)

    def test_404_is_none(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen", side_effect=http_error(404)):
            self.assertIsNone(f.get("https://x/1"))

    def test_backs_off_on_429_then_succeeds(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen",
                               side_effect=[http_error(429), Response(b"ok")]):
            self.assertEqual(f.get("https://x/1"), "ok")
        self.assertIn(mock.call(60), sleep.call_args_list)  # back-off of 60s after the first 429
        self.assertEqual(f.requests, 2)

    def test_gives_up_after_retries(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen", side_effect=http_error(503)):
            with self.assertRaises(urllib.error.HTTPError):
                f.get("https://x/1", retries=3)
        self.assertEqual(f.requests, 3)

    def test_other_http_errors_are_not_retried(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen", side_effect=http_error(403)):
            with self.assertRaises(urllib.error.HTTPError):
                f.get("https://x/1")
        self.assertEqual(f.requests, 1)

    def test_wait_keeps_at_least_the_delay_between_requests(self, sleep):
        f = make_fetcher(delay=20)
        f.last_request = 1000.0
        with mock.patch.object(fetch.time, "monotonic", return_value=1005.0), \
                mock.patch.object(fetch.random, "uniform", return_value=0.0):
            f.wait()
        sleep.assert_called_once_with(15.0)  # 20s gap, 5s already passed


if __name__ == "__main__":
    unittest.main()
