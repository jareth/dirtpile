"""
Polite HTTP fetching and file helpers shared by the scrapers.

Crawling rules (see CLAUDE.md): at least 15 seconds between requests plus jitter,
respect robots.txt, back off on 429/5xx, and let callers stop after repeated failures.

Standard library only.
"""
import datetime as dt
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
        """Return the response body, or None on 404. Raises PermissionError if
        robots.txt disallows the URL, and the last error after `retries` attempts."""
        if not self.robots.can_fetch(self.user_agent, url):
            raise PermissionError(f"robots.txt disallows {url}")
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
                if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                    backoff = 60 * attempt
                    print(f"  HTTP {e.code}, backing off {backoff}s", flush=True)
                    time.sleep(backoff)
                    continue
                raise
            except urllib.error.URLError as e:
                if attempt < retries:
                    print(f"  network error ({e.reason}), retrying", flush=True)
                    time.sleep(30 * attempt)
                    continue
                raise

    def get(self, url, retries=3):
        """Return the response as text, or None on 404."""
        body = self.get_bytes(url, retries)
        return None if body is None else body.decode("utf-8", errors="replace")
