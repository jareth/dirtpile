"""
Polite HTTP fetching and file helpers shared by the scrapers.

Crawling rules (see CLAUDE.md): at least 15 seconds between requests plus jitter,
respect robots.txt, back off on 429/5xx, and let callers stop after repeated failures.

Standard library only.
"""
import datetime as dt
import email.utils
import http.client
import json
import random
import sys
import time
import urllib.error
import urllib.request
import urllib.robotparser
from pathlib import Path

BASE = "https://www.abc.net.au"
MIN_DELAY = 15.0
RETRY_STATUSES = (429, 500, 502, 503, 504)
MAX_RETRY_AFTER = 30 * 60  # a site asking for a longer wait than this gets it: we stop


class RobotsDisallowed(Exception):
    """robots.txt doesn't allow the URL. Its own type: a PermissionError can also be a
    locked file on Windows, which isn't a reason to think the site said no (review C1)."""


class FetchError(Exception):
    """The site couldn't be fetched after the retries: an HTTP error (`status`) or a
    network failure. Anything else from a fetch is a bug, not the site (review C2)."""

    def __init__(self, message, status=None, stop_run=False):
        super().__init__(message)
        self.status = status
        self.stop_run = stop_run  # the site asked us to go away for a long while


def retry_after(headers, now=None):
    """Seconds a Retry-After header asks for (a number or an HTTP date), or None."""
    value = (headers or {}).get("Retry-After")
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return max(0, (when - (now or dt.datetime.now(dt.timezone.utc))).total_seconds())


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def user_agent(name, contact=""):
    ua = f"UnearthedExplorer-{name}/0.2 (research crawl; 1 req/15s"
    return ua + (f"; contact: {contact})" if contact else ")")


def write_json(path, obj):
    """Write JSON atomically, so an interrupted run never leaves a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


class RawFileError(Exception):
    """A saved JSON file can't be read: cut short, not UTF-8, not JSON, or not an object."""


def read_json(path):
    """A saved JSON object (raw record, history, snapshot), or RawFileError."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise RawFileError(f"{path}: {e}") from e
    if not isinstance(data, dict):
        raise RawFileError(f"{path}: not a JSON object")
    return data


def iter_json(paths):
    """(path, data) for each file that reads; the others are reported and skipped, so
    one bad file never stops a build or a scan (review C7)."""
    for p in paths:
        try:
            yield p, read_json(p)
        except RawFileError as e:
            print(f"  skipping unreadable {e}", flush=True)


class Fetcher:
    def __init__(self, delay, user_agent):
        if delay < MIN_DELAY:
            sys.exit(f"Delay must be at least {MIN_DELAY:.0f} seconds.")
        self.delay = delay
        self.user_agent = user_agent
        self.last_request = 0.0
        self.requests = 0
        self.robots = urllib.robotparser.RobotFileParser(f"{BASE}/robots.txt")
        try:
            self.robots.read()
        except Exception as e:  # robots unreachable: be conservative and stop
            sys.exit(f"Could not read robots.txt ({e}); stopping.")

    def wait(self):
        # At least `delay` seconds between requests, plus a little jitter.
        gap = self.delay + random.uniform(0, 3)
        remaining = self.last_request + gap - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)

    def get_bytes(self, url, retries=3):
        """Return the response body, or None on 404. Raises RobotsDisallowed if robots.txt
        disallows the URL, and FetchError once `retries` attempts have failed.

        Retried: 429 and 5xx (waiting at least as long as Retry-After asks), and network
        failures, including a timeout or dropped connection while reading the body."""
        if not self.robots.can_fetch(self.user_agent, url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        for attempt in range(1, retries + 1):
            self.wait()
            self.last_request = time.monotonic()
            self.requests += 1
            req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                asked = retry_after(e.headers) if e.code in RETRY_STATUSES else None
                if asked is not None and asked > MAX_RETRY_AFTER:
                    raise FetchError(f"HTTP {e.code} for {url}, asked to wait {asked / 60:.0f} min",
                                     e.code, stop_run=True) from e
                if e.code not in RETRY_STATUSES or attempt == retries:
                    raise FetchError(f"HTTP {e.code} for {url}", e.code) from e
                backoff = max(60 * attempt, asked or 0)
                print(f"  HTTP {e.code}, backing off {backoff:.0f}s", flush=True)
                time.sleep(backoff)
            # URLError (no connection), and from the read: TimeoutError, ConnectionResetError
            # (both OSError) and IncompleteRead (an HTTPException). Only the network is in
            # this try, so an OSError here isn't a local file problem.
            except (OSError, http.client.HTTPException) as e:
                reason = getattr(e, "reason", None) or e
                if attempt == retries:
                    raise FetchError(f"network error for {url}: {reason!r}") from e
                print(f"  network error ({reason!r}), retrying", flush=True)
                time.sleep(30 * attempt)

    def get(self, url, retries=3):
        """Return the response as text, or None on 404."""
        body = self.get_bytes(url, retries)
        return None if body is None else body.decode("utf-8", errors="replace")
