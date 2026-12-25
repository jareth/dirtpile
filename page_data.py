"""
Extract the embedded JSON data from an Unearthed page.

The site has used two Next.js formats:

- "next_data" (Pages Router, seen until Nov 2026): one
  <script id="__NEXT_DATA__"> block holding props.pageProps.
- "rsc" (App Router, seen from Dec 2026): React Server Components rows streamed in
  self.__next_f.push([1, "..."]) scripts. Page data sits in the props of React
  elements, e.g. ["$", "$L35", null, {"profile": ..., "reviewsOnArtist": ...}].

find_props(html, key) returns the first props object that contains `key`, whichever
format the page uses, so callers don't need to care which one they got.

Standard library only.
"""
import json
import re

from common import ARTIST_URL_RE, is_slug

# Script tags as a browser reads them: any case, and anything up to the ">" in the closing
# tag. These only find data; nothing here filters or runs a page's scripts.
NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script\b[^>]*>',
    re.DOTALL | re.IGNORECASE,
)
SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script\b[^>]*>", re.DOTALL | re.IGNORECASE)
FLIGHT_PUSH_RE = re.compile(r"^\s*self\.__next_f\.push\((\[.*\])\)\s*;?\s*$", re.DOTALL)
DEPLOYMENT_RE = re.compile(r'<html[^>]*\bdata-dpl-id="([^"]+)"')
ROW_ID_RE = re.compile(rb"([0-9a-f]+):")
REF_RE = re.compile(r"^\$@?([0-9a-f]+)$")

# Site-wide config that appears on every page; not artist data, never stored.
DROP_KEYS = {
    "bannerPrepared", "developerFlags", "maintenanceMode",
    "maintenanceBannerPrepared", "mastheadPrepared", "profilesProviderPrepared",
    "searchConfig", "ugcApiBaseUrl", "snowplowPrepared", "spamNoindexEnabled",
}


class PageFormatError(ValueError):
    """The page has neither known data format, or lacks the data asked for."""


def _page_errors(fn):
    """Report anything a malformed page breaks while parsing (a missing key, a list where
    a dict should be, bad JSON) as PageFormatError, with the original as its cause, so
    the crawler counts it as a page problem and not a bug in the crawler (review C8)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except PageFormatError:
            raise
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError) as e:
            raise PageFormatError(f"{fn.__name__}: page data not as expected ({e!r})") from e
    return wrapper


# --- RSC (App Router) -------------------------------------------------------

def flight_payload(html):
    """Concatenate the RSC payload strings pushed by the page's inline scripts."""
    parts = []
    for body in SCRIPT_RE.findall(html):
        m = FLIGHT_PUSH_RE.match(body)
        if not m:
            continue
        try:
            item = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if len(item) > 1 and item[0] == 1 and isinstance(item[1], str):
            parts.append(item[1])
    return "".join(parts)


def flight_rows(payload):
    """Split an RSC payload into {row_id: raw text}.

    Rows look like `<hex id>:<data>\\n`. Text rows are `<id>:T<hex byte length>,<text>`
    and have no newline after them, so they must be read by length (in UTF-8 bytes).
    """
    data = payload.encode("utf-8")
    rows, pos = {}, 0
    while pos < len(data):
        if data[pos:pos + 1] == b"\n":
            pos += 1
            continue
        m = ROW_ID_RE.match(data, pos)
        if not m:  # unexpected; skip the rest of this line
            nl = data.find(b"\n", pos)
            pos = len(data) if nl < 0 else nl + 1
            continue
        row_id, pos = m.group(1).decode(), m.end()
        if data[pos:pos + 1] == b"T":
            comma = data.index(b",", pos)
            length = int(data[pos + 1:comma], 16)
            start = comma + 1
            rows[row_id] = "T" + data[start:start + length].decode("utf-8", errors="replace")
            pos = start + length
        else:
            nl = data.find(b"\n", pos)
            end = len(data) if nl < 0 else nl
            rows[row_id] = data[pos:end].decode("utf-8", errors="replace")
            pos = end + 1
    return rows


def parse_rows(rows):
    """Decode the JSON rows; skip module imports (I), hints (H...) and text (T)."""
    parsed = {}
    for row_id, text in rows.items():
        if not text or text[0] not in '[{"':
            continue
        try:
            parsed[row_id] = json.loads(text)
        except json.JSONDecodeError:
            continue
    return parsed


def resolve_refs(value, parsed, _depth=0):
    """Replace "$<id>" / "$@<id>" references with the row they point to, and unescape
    "$$". Other $-strings ("$undefined", "$L35" component refs, dates) are left as is."""
    if _depth > 50:
        return value
    if isinstance(value, dict):
        return {k: resolve_refs(v, parsed, _depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_refs(v, parsed, _depth + 1) for v in value]
    if isinstance(value, str) and value.startswith("$"):
        if value.startswith("$$"):
            return value[1:]
        m = REF_RE.match(value)
        if m and m.group(1) in parsed:
            return resolve_refs(parsed[m.group(1)], parsed, _depth + 1)
    return value


def missing_rows(value, rows, parsed):
    """Ids of the rows that `value` needs, directly or through other rows, but that never
    arrived or aren't whole JSON: part of the page was lost. Rows of other kinds (text,
    imports) count as arrived."""
    missing, seen, stack = set(), set(), [value]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
        elif isinstance(v, str) and (m := REF_RE.match(v)) and m.group(1) not in seen:
            row_id = m.group(1)
            seen.add(row_id)
            if row_id in parsed:
                stack.append(parsed[row_id])
            elif rows.get(row_id, "{")[:1] in ("{", "[", '"'):
                missing.add(row_id)
    return missing


def _find_dict_with(obj, key):
    """Depth-first search for the first dict that has `key`."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            if key in o:
                return o
            stack.extend(reversed(list(o.values())))
        elif isinstance(o, list):
            stack.extend(reversed(o))
    return None


# --- Public API -------------------------------------------------------------

def detect_format(html):
    if NEXT_DATA_RE.search(html):
        return "next_data"
    if "self.__next_f.push(" in html:
        return "rsc"
    return None


@_page_errors
def find_props(html, key):
    """Return (props, meta) for the first props object containing `key`.

    meta has "format" ("next_data" or "rsc") and "buildId" (Pages Router build id)
    or "deploymentId" (App Router data-dpl-id), for recording in the raw file.
    Raises PageFormatError if the page has no known format or no such props, or if part
    of the props' data is missing (a page cut short, say): a half-read page must not be
    saved over a good record.
    """
    fmt = detect_format(html)
    if fmt == "next_data":
        data = json.loads(NEXT_DATA_RE.search(html).group(1))
        props = _find_dict_with(data["props"]["pageProps"], key)
        meta = {"format": fmt, "buildId": data.get("buildId")}
    elif fmt == "rsc":
        rows = flight_rows(flight_payload(html))
        parsed = parse_rows(rows)
        props = None
        for row_id in parsed:  # rows keep payload order
            found = _find_dict_with(parsed[row_id], key)
            if found is not None:
                if missing := missing_rows(clean_page_props(found), rows, parsed):
                    raise PageFormatError(f'Part of the "{key}" data is missing from the page '
                                          f"(rows {', '.join(sorted(missing))}).")
                props = resolve_refs(found, parsed)
                break
        dpl = DEPLOYMENT_RE.search(html)
        meta = {"format": fmt, "deploymentId": dpl.group(1) if dpl else None}
    else:
        raise PageFormatError("No __NEXT_DATA__ or RSC payload found; page structure may have changed.")
    if props is None:
        raise PageFormatError(f'No "{key}" data found in {fmt} page; page structure may have changed.')
    return props, meta


# --- Unearthed pages --------------------------------------------------------

def clean_page_props(page_props):
    return {k: v for k, v in page_props.items() if k not in DROP_KEYS}


@_page_errors
def extract_artist(html, slug):
    """Return (pageProps, meta) for an artist page in either page format."""
    props, meta = find_props(html, "profile")
    profile = props.get("profile")
    if not isinstance(profile, dict) or profile.get("slug") != slug:
        raise PageFormatError(f"Found 'profile' data, but not for {slug}; page structure may have changed.")
    return props, meta


@_page_errors
def extract_episode(html):
    """Return (data, meta) for a program episode page: the page's content block
    (pageProps.data, without site navigation and config) with its tracklist."""
    data, meta = find_props(html, "documentProps")
    tracklist = (data.get("documentProps") or {}).get("tracklistPrepared")
    if tracklist is not None and not isinstance(tracklist.get("items"), list):
        raise PageFormatError("Episode tracklist has no items list; page structure may have changed.")
    return data, meta


def artist_slugs(obj):
    """Collect the Unearthed artist slugs an object refers to: {"artist": {"slug"}},
    profiles and reviewers with userType "artist", and artist page URLs in strings.
    Values that aren't valid slugs (is_slug) are left out."""
    found = set()
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            artist = o.get("artist")
            if isinstance(artist, dict):
                found.add(artist.get("slug"))
            if o.get("userType") == "artist":
                found.add(o.get("slug"))
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
        elif isinstance(o, str) and "/triplejunearthed/artist/" in o:
            found.update(ARTIST_URL_RE.findall(o))
    return {s for s in found if is_slug(s)}
