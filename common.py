"""Helpers every script shares (review Q1): where things are, the site's URLs, artist
slugs, times, saved JSON files, the parts of a raw artist record, and splitting the
free-text lists artists fill in. Standard library only, and no network.
"""
import datetime as dt
import json
import os
import re
from pathlib import Path

# --- Where things are --------------------------------------------------------
# From this file's folder, so a script finds the project's data wherever it's run from
# (review K5).
ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
STATE = ROOT / "data" / "state" / "crawl.json"

# --- The site ----------------------------------------------------------------
BASE = "https://www.abc.net.au"
HOME_URL = f"{BASE}/triplejunearthed"
ARTIST_URL = f"{BASE}/triplejunearthed/artist/{{slug}}"

# --- Artist slugs ------------------------------------------------------------
# As Unearthed uses them: lowercase letters, digits and hyphens, and some start with a
# hyphen (-brycen9). Slugs become file names (data/raw/artists/<slug>.json) and URLs, so
# anything else from page data is dropped (review S3).
SLUG_RE = re.compile(r"[a-z0-9-]{1,100}")
ARTIST_URL_RE = re.compile(r"/triplejunearthed/artist/([a-z0-9-]+)")


def is_slug(value):
    """True for a string that is safe to use as an artist slug (see SLUG_RE)."""
    return isinstance(value, str) and SLUG_RE.fullmatch(value) is not None


def check_slug(value):
    """Return value if it is a valid slug, else raise ValueError."""
    if not is_slug(value):
        raise ValueError(f"not a valid artist slug: {value!r}")
    return value


# --- Times -------------------------------------------------------------------

def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def stamp():
    """A file name for a snapshot taken now: 20261220T101500Z."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def parse_time(s):
    """A date or time from the site or our own files, or None if it isn't one. One
    without a timezone is taken as UTC, so it compares with the rest (review C10)."""
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


# --- Saved files -------------------------------------------------------------

def write_text(path, text):
    """Write a file atomically, so an interrupted run never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


class Abort(Exception):
    """A problem that ends the command, with a message for the person running it. Library
    code raises it, so callers and tests can catch it; only a script's main() turns it
    into an exit (review C4)."""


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


# --- A raw artist record -----------------------------------------------------
# {"crawledAt", "url", ..., "pageProps": {"profile": {...}, "reviewsOnArtist": {"reviews",
# "pagination"}, "reviewsByUser": {...}}}, as the site provides it.

def page_props(rec):
    return (rec or {}).get("pageProps") or {}


def profile(rec):
    return page_props(rec).get("profile") or {}


def reviews(rec, key="reviewsOnArtist"):
    """The reviews shown on the page: on the artist's tracks, or (reviewsByUser) by them."""
    return (page_props(rec).get(key) or {}).get("reviews") or []


def review_total(rec, key="reviewsOnArtist"):
    """The page's count of all the reviews, beyond the newest it shows (or the number
    shown, when the page doesn't say)."""
    r = page_props(rec).get(key) or {}
    return (r.get("pagination") or {}).get("total", len(r.get("reviews") or []))


# --- Free-text lists ---------------------------------------------------------

def norm_space(s):
    return re.sub(r"\s+", " ", s).strip()


def split_list(text):
    """Split a free-text list (tags, Sounds Like, members) into items: artists separate
    them with commas, semicolons, slashes, bars or new lines. Lists are tolerated too."""
    if not text:
        return []
    if isinstance(text, list):
        text = ",".join(x if isinstance(x, str) else str(x.get("name", "")) if isinstance(x, dict) else str(x)
                        for x in text)
    return [x for x in (norm_space(p) for p in re.split(r"[,;/|\n]+", text)) if x]
