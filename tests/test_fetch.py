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


def http_error(code, headers=None):
    return urllib.error.HTTPError("https://x", code, "err", headers or {}, None)


class FailingRead(io.BytesIO):
    """A response whose body read fails, as a timeout or dropped connection does."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, *a):
        raise self.error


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
            with self.assertRaises(fetch.RobotsDisallowed):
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
            with self.assertRaises(fetch.FetchError):
                f.get("https://x/1", retries=3)
        self.assertEqual(f.requests, 3)

    def test_other_http_errors_are_not_retried(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen", side_effect=http_error(403)):
            with self.assertRaises(fetch.FetchError):
                f.get("https://x/1")
        self.assertEqual(f.requests, 1)

    # Review C1: robots.txt refusing a URL has its own type, not PermissionError (which
    # is also what a locked file raises on Windows).
    def test_robots_refusal_is_not_a_permission_error(self, sleep):
        self.assertFalse(issubclass(fetch.RobotsDisallowed, PermissionError))
        self.assertFalse(issubclass(fetch.RobotsDisallowed, OSError))

    # Review C3: network failures while reading the body are retried too.
    def test_failures_while_reading_are_retried(self, sleep):
        import http.client
        for error in (TimeoutError("timed out"), ConnectionResetError(10054, "reset"),
                      http.client.IncompleteRead(b"par", 100), urllib.error.URLError("no route")):
            f = make_fetcher()
            with mock.patch.object(fetch.urllib.request, "urlopen",
                                   side_effect=[FailingRead(error), Response(b"ok")]):
                self.assertEqual(f.get("https://x/1"), "ok", error)
            self.assertEqual(f.requests, 2)

    def test_network_failure_after_retries_is_a_fetch_error(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen",
                               side_effect=lambda *a, **k: FailingRead(TimeoutError("timed out"))):
            with self.assertRaises(fetch.FetchError) as e:
                f.get("https://x/1", retries=3)
        self.assertIsInstance(e.exception.__cause__, TimeoutError)
        self.assertEqual(f.requests, 3)

    def test_http_failure_keeps_its_status(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen", side_effect=http_error(403)):
            with self.assertRaises(fetch.FetchError) as e:
                f.get("https://x/1")
        self.assertEqual(e.exception.status, 403)
        self.assertFalse(e.exception.stop_run)

    def test_waits_as_long_as_retry_after_asks(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen",
                               side_effect=[http_error(429, {"Retry-After": "240"}), Response(b"ok")]):
            self.assertEqual(f.get("https://x/1"), "ok")
        self.assertIn(mock.call(240), sleep.call_args_list)
        self.assertNotIn(mock.call(60), sleep.call_args_list)

    def test_short_retry_after_still_backs_off_a_minute(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen",
                               side_effect=[http_error(503, {"Retry-After": "5"}), Response(b"ok")]):
            f.get("https://x/1")
        self.assertIn(mock.call(60), sleep.call_args_list)

    def test_very_long_retry_after_stops_the_run(self, sleep):
        f = make_fetcher()
        with mock.patch.object(fetch.urllib.request, "urlopen",
                               side_effect=http_error(429, {"Retry-After": "86400"})):
            with self.assertRaises(fetch.FetchError) as e:
                f.get("https://x/1")
        self.assertTrue(e.exception.stop_run)
        self.assertEqual(f.requests, 1)  # no retry

    def test_wait_keeps_at_least_the_delay_between_requests(self, sleep):
        f = make_fetcher(delay=20)
        f.last_request = 1000.0
        with mock.patch.object(fetch.time, "monotonic", return_value=1005.0), \
                mock.patch.object(fetch.random, "uniform", return_value=0.0):
            f.wait()
        sleep.assert_called_once_with(15.0)  # 20s gap, 5s already passed


class ReadJsonTest(unittest.TestCase):
    """Review C7: one shared reader for saved files."""
    BAD = (b'{"cut short', b"\xff\xfe\x00\x01", b"not json", b"[1, 2]", b"")

    def test_bad_files_raise_one_error_naming_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            for i, body in enumerate(self.BAD):
                p = Path(d) / f"{i}.json"
                p.write_bytes(body)
                with self.assertRaises(fetch.RawFileError) as e:
                    fetch.read_json(p)
                self.assertIn(str(p), str(e.exception))
            with self.assertRaises(fetch.RawFileError):
                fetch.read_json(Path(d) / "missing.json")

    def test_iter_json_reports_and_skips_bad_files(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i, body in enumerate((b'{"a": 1}',) + self.BAD + (b'{"b": 2}',)):
                paths.append(Path(d) / f"{i}.json")
                paths[-1].write_bytes(body)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                got = list(fetch.iter_json(paths))
        self.assertEqual([data for _, data in got], [{"a": 1}, {"b": 2}])
        self.assertEqual(out.getvalue().count("skipping unreadable"), len(self.BAD))


if __name__ == "__main__":
    unittest.main()


class RetryAfterTest(unittest.TestCase):
    def test_seconds_and_dates(self):
        import datetime as dt
        now = dt.datetime(2026, 12, 20, 10, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(fetch.retry_after({"Retry-After": "120"}, now), 120)
        self.assertEqual(fetch.retry_after({"Retry-After": "Sun, 20 Dec 2026 10:05:00 GMT"}, now), 300)
        self.assertEqual(fetch.retry_after({"Retry-After": "Sun, 20 Dec 2026 09:00:00 GMT"}, now), 0)
        for headers in ({}, None, {"Retry-After": ""}, {"Retry-After": "soon"}, {"Retry-After": "-5"}):
            self.assertIsNone(fetch.retry_after(headers, now), headers)
