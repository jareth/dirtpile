#!/usr/bin/env python3
"""
Artist discovery crawler for triple j Unearthed.

There is no public list of all artists, so this finds them from three sources and
fetches each artist page once:

  1. Radio episode tracklists, listed in the Unearthed sitemap (every play links to
     the artist's Unearthed page).
  2. The homepage, whose 75 newest tracks cover about a week of uploads.
  3. Links on artist pages: artists who reviewed their tracks, and tracks they reviewed.

Every slug found goes into a queue; `artists` works through it, and each artist page
adds more. All progress is saved after every request, so any command can be stopped
(Ctrl+C) and run again to carry on.

Saved artists are also recrawled when the raw files show their saved copy is out of
date (see plan_recrawls): a new upload, review, popular track or new played title seen
after the last fetch, or a review of theirs on another artist's page; plus an
age-based refresh by activity. `artists` plans these at the start of each run and does
triggered recrawls first, then new artists (including ones found during the run),
then age refreshes. Each fetch appends to
data/raw/history/<slug>.json (see history.py).

Run only one command at a time: each keeps the state in memory and saves it after every
request, so two runs would overwrite each other's changes. Every command but `status`
takes a lock (data/state/crawl.lock), so a second run stops at once with the first one's
process ID. The lock belongs to the process: if a run is killed, it goes with it.

Commands (network ones wait 15s+ between requests):
    py crawl.py status                       queue and file counts (offline)
    py crawl.py rebuild                      rebuild the queue from raw files (offline)
    py crawl.py due                          plan recrawls and list them (offline)
    py crawl.py sitemap                      fetch the episode list (1 request)
    py crawl.py homepage                     save a homepage snapshot (1 request)
    py crawl.py episodes --limit 200         fetch unsaved episodes, newest first
    py crawl.py artists --max-hours 8        recrawl artists that are due, and fetch new ones

Common options: --contact EMAIL_OR_URL (added to the User-Agent), --delay SECONDS
(min 15), --limit N, --max-hours H.

Output (raw, as the site provides it; see project-history.md):
    data/raw/sitemap/<timestamp>.json             episode URLs from the sitemap
    data/raw/homepage/<timestamp>.json            homepage sections (tracks, latest reviews)
    data/raw/episodes/<program>/<id>.json         episode page content and tracklist
    data/raw/artists/<slug>.json                  artist record (latest fetch)
    data/raw/history/<slug>.json                  fetch history: counts, what dropped off
    data/state/crawl.json                         queues, 404s and failures (rebuildable)
"""
import argparse
import collections
import datetime as dt
import gzip
import itertools
import json
import os
import re
import sys
import time
from pathlib import Path

import common
import history
from common import (ARTIST_URL, Abort, ARTIST_URL_RE, BASE, HOME_URL, RawFileError, check_slug, is_slug, iter_json,
                    now_iso, parse_time, read_json, stamp, write_json)
from fetch import Fetcher, FetchError, RobotsDisallowed, user_agent
from page_data import (PageFormatError, artist_slugs, clean_page_props, extract_artist, extract_episode,
                       find_props)

SITEMAP_URL = f"{BASE}/sitemaps/sitemap-triplejunearthed-0.xml.gz"
# /triplejunearthed/programs/<program>/[<show-slug>/]<episode id>
EPISODE_RE = re.compile(r"/triplejunearthed/programs/([a-z0-9-]+)/(?:([a-z0-9-]+)/)?(\d+)/?$")
# Sitemap groups ("<program>/<show-slug>") whose pages have tracklists (checked Dec 2026).
# Not included: program-unearthed (articles, audio clips, and a "triple-j-unearthed"
# show whose newest page had no tracklist), the podcast, and older pages with no show
# slug. Use --shows all, or name groups, to fetch others.
GENRE_SHOWS = ["always", "cadence", "crush", "drift", "flow-state", "in-the-pit",
               "new-music-hour", "slow-burn", "spiral", "warehouse"]
DEFAULT_SHOWS = ",".join(["unearthed-tops/tops"] + [f"{s}/{s}" for s in GENRE_SHOWS])
MAX_CONSECUTIVE_FAILURES = 5
MAX_ATTEMPTS_PER_ITEM = 3  # across runs, before an item is set aside
EMPTY_PAGES_TO_STOP_GROUP = 10  # pages in a row with no plays before skipping a group's older pages

# Age-based refresh: (last activity within N days, refetch after M days). Activity is the
# newest upload or review we know of. Artists with no activity in a year: yearly.
REFRESH_TIERS = [(60, 28), (180, 75)]
REFRESH_DORMANT_DAYS = 365
POPULAR_REFRESH_DAYS = 7  # a popular track or track of the day refetches if our copy is older
MISSING_RECHECK_DAYS = 365  # 404'd slugs are tried again after this long


# --- State ------------------------------------------------------------------

class StateFileError(Abort):
    """data/state/crawl.json can't be read. Never replaced silently: the 404s and failures
    in it can't be rebuilt from the raw files."""


class CrawlLock:
    """Only one crawl command at a time (review C6). An OS lock on a byte of the lock
    file, so it can't go stale: the system drops it when the process ends, however it
    ends. The file holds the owner's process ID, for the message."""
    LOCK_AT = 4096  # past the PID, so another process can still read it on Windows

    def __init__(self, path):
        self.path = Path(path)
        self.f = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+", encoding="utf-8")
        try:
            self._lock(f)
        except OSError:
            f.seek(0)
            owner = f.read().strip() or "unknown"
            f.close()
            raise Abort(f"Another crawl command is running (process {owner}); run one at a time. "
                        f"Lock: {self.path}") from None
        f.seek(0)
        f.truncate()
        f.write(str(os.getpid()))
        f.flush()
        self.f = f
        return self

    def __exit__(self, *exc):
        try:
            self._lock(self.f, unlock=True)
        finally:
            self.f.close()
        return False

    def _lock(self, f, unlock=False):
        if os.name == "nt":
            import msvcrt
            f.seek(self.LOCK_AT)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB)


class State:
    """Crawl progress in data/state/crawl.json.

    queue:   slug -> {"found": time, "via": where it was first seen}, in discovery order
    recrawl: slug -> {"since": time first due, "reasons": [...], "triggered": bool};
             saved artists due a refetch, replaced by each plan_recrawls()
    missing_artists:  slug -> time of the 404 (for artists never saved)
    missing_episodes: episode URL -> time of the 404
    failed:  slug or episode URL -> {"count": n, "error": last error}
    exhausted: sitemap group -> episode id; that group's pages at or below this id are
             skipped, after EMPTY_PAGES_TO_STOP_GROUP newer pages in a row had no plays
    Saved raw files are the record of what's done; this file can be rebuilt from them.
    """

    def __init__(self, raw, path):
        self.raw = Path(raw)
        self.path = Path(path)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
        except (ValueError, UnicodeDecodeError) as e:  # JSONDecodeError is a ValueError
            raise StateFileError(
                f"Can't read the state file {self.path} ({e}). Move it aside, then run "
                f"`py crawl.py rebuild` to queue every artist the raw files mention again; the "
                f"404s and failures it recorded will be tried again.") from e
        self.queue = data.get("queue", {})
        self.missing_artists = data.get("missing_artists", {})
        self.missing_episodes = data.get("missing_episodes", {})
        # Before 21 Dec both were one "missing", told apart by a "/" in the key (review Q3).
        for key, when in (data.get("missing") or {}).items():
            (self.missing_episodes if "/" in key else self.missing_artists).setdefault(key, when)
        self.failed = data.get("failed", {})
        self.exhausted = data.get("exhausted", {})
        self.recrawl = data.get("recrawl", {})
        # Slugs become file paths: drop any the state file has that aren't valid.
        for name in ("queue", "recrawl"):
            bad = [k for k in getattr(self, name) if not is_slug(k)]
            for k in bad:
                del getattr(self, name)[k]
            if bad:
                print(f"  dropped {len(bad)} invalid slugs from the state file's {name}: {bad[:5]}")

    def save(self):
        write_json(self.path, {"updatedAt": now_iso(), "queue": self.queue,
                               "recrawl": self.recrawl, "missing_artists": self.missing_artists,
                               "missing_episodes": self.missing_episodes,
                               "failed": self.failed, "exhausted": self.exhausted})

    def artist_path(self, slug):
        return self.raw / "artists" / f"{check_slug(slug)}.json"

    def saved_artists(self):
        return {p.stem for p in (self.raw / "artists").glob("*.json")}

    def enqueue(self, slugs, via):
        added = 0
        for slug in sorted(s for s in slugs if is_slug(s)):
            if slug in self.queue or slug in self.missing_artists or self.artist_path(slug).exists():
                continue
            self.queue[slug] = {"found": now_iso(), "via": via}
            added += 1
        return added

    def record_failure(self, key, error):
        f = self.failed.setdefault(key, {"count": 0})
        f["count"] += 1
        f["error"] = repr(error)[:300]
        return f["count"]


# --- Running a batch of requests -------------------------------------------

class Batch:
    """Applies --limit, --max-hours and the consecutive-failure stop."""

    def __init__(self, limit, max_hours):
        self.limit = limit
        self.deadline = time.monotonic() + max_hours * 3600 if max_hours else None
        self.done = 0
        self.consecutive_failures = 0

    def more(self):
        if self.limit is not None and self.done >= self.limit:
            print(f"Reached --limit {self.limit}.")
            return False
        if self.deadline is not None and time.monotonic() >= self.deadline:
            print("Reached --max-hours.")
            return False
        return True

    def ok(self):
        self.done += 1
        self.consecutive_failures = 0

    def fail(self):
        self.done += 1
        self.consecutive_failures += 1
        if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            print(f"{MAX_CONSECUTIVE_FAILURES} failures in a row; stopping so we don't hammer the site.")
            return False
        return True


# --- Sitemap ----------------------------------------------------------------

def latest(folder):
    files = sorted(Path(folder).glob("*.json"))
    return files[-1] if files else None


def show_key(ep):
    """The page's sitemap group, "<program>/<show-slug>" ("<program>/-" if none)."""
    m = EPISODE_RE.search(ep["url"])
    return f"{m.group(1)}/{m.group(2) or '-'}" if m else f"{ep['program']}/?"


def show_filter(shows):
    """Return a test for --shows: "all", or comma-separated "program/show" or "program"."""
    wanted = {x.strip() for x in (shows or "").split(",") if x.strip()}
    if not wanted or "all" in wanted:
        return lambda ep: True
    return lambda ep: show_key(ep) in wanted or ep["program"] in wanted


def parse_sitemap(xml):
    urls = re.findall(r"<loc>\s*(.*?)\s*</loc>", xml)
    episodes, other = [], []
    for u in urls:
        m = EPISODE_RE.search(u)
        if m:
            episodes.append({"url": u, "program": m.group(1), "id": m.group(3)})
        else:
            other.append(u)
    return episodes, other


def cmd_sitemap(state, fetcher, args):
    print(f"Fetching {SITEMAP_URL}", flush=True)
    body = fetcher.get_bytes(SITEMAP_URL)
    if body is None:
        raise Abort("Sitemap not found (404).")
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    episodes, other = parse_sitemap(body.decode("utf-8", errors="replace"))
    if not episodes:
        raise Abort("No episode URLs in the sitemap; its structure may have changed.")
    path = state.raw / "sitemap" / f"{stamp()}.json"
    write_json(path, {"crawledAt": now_iso(), "url": SITEMAP_URL,
                      "episodes": episodes, "otherUrls": other})
    groups = {}
    for e in episodes:
        groups[show_key(e)] = groups.get(show_key(e), 0) + 1
    print(f"{len(episodes)} program pages, {len(other)} other URLs -> {path}")
    print("By group: " + ", ".join(f"{k} ({v})" for k, v in sorted(groups.items(), key=lambda x: -x[1]) if v > 2))


# --- Homepage ---------------------------------------------------------------

def cmd_homepage(state, fetcher, args):
    print(f"Fetching {HOME_URL}", flush=True)
    html = fetcher.get(HOME_URL)
    if html is None:
        raise Abort("Homepage not found (404).")
    try:
        # The props holding every homepage section: tracksShowcase (newest, popular and
        # track of the day) and reviewsShowcase (latest reviews), among others.
        sections, meta = find_props(html, "reviewsShowcase")
    except PageFormatError as e:
        print(f"Homepage: {e}; saving the track lists only", flush=True)
        try:
            showcase, meta = find_props(html, "discoverTracks")
        except PageFormatError as e2:
            raise Abort(f"Homepage: {e2}") from e2
        sections = {"tracksShowcase": showcase}
    sections = clean_page_props(sections)
    path = state.raw / "homepage" / f"{stamp()}.json"
    write_json(path, {"crawledAt": now_iso(), "url": HOME_URL, **meta, **sections})
    added = state.enqueue(artist_slugs(sections), f"homepage:{path.stem}")
    state.save()
    tracks = len((sections.get("tracksShowcase") or {}).get("discoverTracks") or [])
    reviews = len((sections.get("reviewsShowcase") or {}).get("reviews") or [])
    print(f"{tracks} new tracks and {reviews} reviews saved -> {path}; {added} new artists queued. "
          f"Recrawls are planned at the start of the next `artists` run.")


# --- Episodes ---------------------------------------------------------------

def episode_path(state, ep):
    return state.raw / "episodes" / ep["program"] / f"{ep['id']}.json"


def pending_episodes(state, args):
    sm = latest(state.raw / "sitemap")
    if sm is None:
        raise Abort("No sitemap saved yet. Run: py crawl.py sitemap")
    try:
        episodes = read_json(sm).get("episodes")
    except RawFileError as e:
        episodes = e
    if not isinstance(episodes, list):
        raise Abort(f"Can't read the episode list in {sm}. Move it aside and run: py crawl.py sitemap")
    wanted = show_filter(args.shows)
    todo = [e for e in episodes
            if wanted(e)
            and int(e["id"]) > int(state.exhausted.get(show_key(e), 0))
            and e["url"] not in state.missing_episodes
            and state.failed.get(e["url"], {}).get("count", 0) < MAX_ATTEMPTS_PER_ITEM
            and not episode_path(state, e).exists()]
    todo.sort(key=lambda e: int(e["id"]), reverse=True)  # ids rise over time: newest first
    return sm, todo


def cmd_episodes(state, fetcher, args):
    sm, todo = pending_episodes(state, args)
    print(f"{len(todo)} episodes to fetch (from {sm.name})", flush=True)
    batch = Batch(args.limit, args.max_hours)
    empty_run = {}  # sitemap group -> pages in a row with no plays, this run
    for ep in todo:
        if not batch.more():
            break
        group = show_key(ep)
        if int(ep["id"]) <= int(state.exhausted.get(group, 0)):
            continue
        label = f"[{batch.done + 1}/{len(todo)}] {ep['program']}/{ep['id']}"
        try:
            html = fetcher.get(ep["url"])
            if html is None:
                state.missing_episodes[ep["url"]] = now_iso()
                state.save()
                batch.ok()
                print(f"{label}: 404", flush=True)
                continue
            data, meta = extract_episode(html)
            path = episode_path(state, ep)
            write_json(path, {"crawledAt": now_iso(), "url": ep["url"], **meta,
                              "program": ep["program"], "episodeId": ep["id"], "data": data})
            tracklist = (data.get("documentProps") or {}).get("tracklistPrepared") or {}
            items = tracklist.get("items") or []
            total = (tracklist.get("pagination") or {}).get("total")
            # Whole page, not just the tracklist: articles link artists in their text.
            added = state.enqueue(artist_slugs(data), f"episode:{ep['program']}/{ep['id']}")
            state.failed.pop(ep["url"], None)
            empty_run[group] = 0 if items else empty_run.get(group, 0) + 1
            if empty_run[group] >= EMPTY_PAGES_TO_STOP_GROUP:
                state.exhausted[group] = ep["id"]
                print(f"  {EMPTY_PAGES_TO_STOP_GROUP} {group} pages in a row had no plays; "
                      f"skipping its pages from id {ep['id']} down (see `exhausted` in the state file)")
            state.save()
            batch.ok()
            note = f" (tracklist total {total}, only {len(items)} on page)" if total and total > len(items) else ""
            print(f"{label}: {len(items)} plays, {added} new artists queued{note}", flush=True)
        # Only the site's failures count against an item and towards stopping the run:
        # anything else is a bug here, so it stops the run with a traceback (main saves
        # the state first). robots.txt refusing a URL also ends the run (in main).
        except (FetchError, PageFormatError) as e:
            if getattr(e, "stop_run", False):
                raise
            state.record_failure(ep["url"], e)
            state.save()
            print(f"{label}: FAILED {e!r}", flush=True)
            if not batch.fail():
                break
    print(f"Done: {batch.done} requests. Queue now {len(state.queue)} artists.")


# --- Recrawl planning (offline) -------------------------------------------

def iter_raw(folder):
    return iter_json(sorted(Path(folder).rglob("*.json")))


def artist_summaries(state):
    """slug -> what the saved copy holds: fetch time, known tracks/titles/reviews,
    newest activity, and whether the artist is gone (404 on the last fetch)."""
    out = {}
    for p, rec in iter_raw(state.raw / "artists"):
        h = history.read_history(state.raw, p.stem)
        k = history.known(rec, h)
        dates = [parse_time(t.get("uploadedOn")) for t in history.shown_tracks(rec)]
        dates += [parse_time(r.get("reviewedOn")) for r in common.reviews(rec)]
        for f in h.get("fetches") or []:
            dates += [parse_time(t.get("uploadedOn")) for t in f.get("droppedTracks") or []]
            dates += [parse_time(r.get("reviewedOn")) for r in f.get("droppedReviews") or []]
        dates = [d for d in dates if d]
        out[p.stem] = {"crawledAt": parse_time(rec.get("crawledAt")), "known": k,
                       "active": max(dates) if dates else None, "gone": history.is_gone(h),
                       "reviewsByUser": common.page_props(rec).get("reviewsByUser")}
    return out


# Each trigger yields (slug, reason, triggered) for saved artists due a refetch: what the
# raw files show that's newer than our copy. `arts` is artist_summaries(). Triggered
# reasons put an artist at the front of the queue; age alone doesn't (review K3).

def newer(arts, slug, when):
    """`when` is after our copy of the artist was fetched."""
    a = arts.get(slug)
    return bool(a and when and (a["crawledAt"] is None or when > a["crawledAt"]))


def homepage_triggers(arts, snapshots):
    """upload: a snapshot taken after our fetch lists a track we don't know.
    popular: their track is popular or track of the day, and our copy is over a week old.
    review: a homepage review of their track, posted after our fetch, that we don't have."""
    for snap in snapshots:
        taken = parse_time(snap.get("crawledAt"))
        ts = snap.get("tracksShowcase") or {}
        for t in ts.get("discoverTracks") or []:
            slug = (t.get("artist") or {}).get("slug")
            if newer(arts, slug, taken) and t.get("id") not in arts[slug]["known"]["tracks"]:
                yield slug, "upload", True
        totd = ts.get("trackOfTheDay")
        for t in (ts.get("popularTracks") or []) + ([totd] if isinstance(totd, dict) else []):
            slug = (t.get("artist") or {}).get("slug")
            a = arts.get(slug)
            if a and taken and (a["crawledAt"] is None or
                                taken - a["crawledAt"] > dt.timedelta(days=POPULAR_REFRESH_DAYS)):
                yield slug, "popular", True
        for r in (snap.get("reviewsShowcase") or {}).get("reviews") or []:
            slug = ((r.get("track") or {}).get("artist") or {}).get("slug")
            if newer(arts, slug, parse_time(r.get("reviewedOn"))) and r.get("id") not in arts[slug]["known"]["reviews"]:
                yield slug, "review", True


def played_triggers(arts, episodes):
    """played: a track title we don't know was first played after our fetch."""
    first_play = {}
    for ep in episodes:
        doc = (ep.get("data") or {}).get("documentProps") or {}
        tl = doc.get("tracklistPrepared") or {}
        when = parse_time(tl.get("from") or (doc.get("datelinePrepared") or {}).get("publishedDate"))
        for item in tl.get("items") or []:
            m = ARTIST_URL_RE.search(item.get("unearthedUrl") or "")
            if not m or m.group(1) not in arts or not when:
                continue
            title = history.norm_title(item.get("title"))
            if title and title not in arts[m.group(1)]["known"]["titles"]:
                key = (m.group(1), title)
                if key not in first_play or when < first_play[key]:
                    first_play[key] = when
    for (slug, _), when in first_play.items():
        if newer(arts, slug, when):
            yield slug, "played", True


def reviewed_triggers(arts):
    """reviewed: another artist's page shows a review of their track, posted after our
    fetch, that we don't have."""
    for slug, a in arts.items():
        for r in (a["reviewsByUser"] or {}).get("reviews") or []:
            other = ((r.get("track") or {}).get("artist") or {}).get("slug")
            if other and other != slug and newer(arts, other, parse_time(r.get("reviewedOn"))) \
                    and r.get("id") not in arts[other]["known"]["reviews"]:
                yield other, "reviewed", True


def age_triggers(arts, now):
    """age: no fetch for a while; how long depends on how recently they were active."""
    for slug, a in arts.items():
        if a["crawledAt"] is None:
            continue
        idle = (now - a["active"]).days if a["active"] else None
        every = next((m for n, m in REFRESH_TIERS if idle is not None and idle <= n), REFRESH_DORMANT_DAYS)
        if (now - a["crawledAt"]).days >= every:
            yield slug, "age", False


def due_recrawls(arts, triggers):
    """Merge the triggers: slug -> {reasons, triggered}, leaving out artists we haven't
    saved and artists whose page has gone."""
    due = {}
    for slug, reason, triggered in triggers:
        a = arts.get(slug)
        if not a or a["gone"]:
            continue
        d = due.setdefault(slug, {"reasons": set(), "triggered": False})
        d["reasons"].add(reason)
        d["triggered"] |= triggered
    return due


def recheck_missing(state, now):
    """Put 404'd artists back in the queue once MISSING_RECHECK_DAYS have passed."""
    rechecked = 0
    for slug, when in list(state.missing_artists.items()):
        w = parse_time(when)
        if w and (now - w).days >= MISSING_RECHECK_DAYS:
            state.missing_artists.pop(slug)
            state.queue.setdefault(slug, {"found": now_iso(), "via": "recheck-404"})
            rechecked += 1
    return rechecked


def plan_recrawls(state, verbose=True):
    """Work out which saved artists are due a refetch, from the raw files alone, and
    save the plan in the state. Triggers only fire on evidence newer than our saved
    copy, so once an artist is refetched its triggers clear (see the *_triggers above).
    Also puts 404'd slugs back in the queue after MISSING_RECHECK_DAYS."""
    now = dt.datetime.now(dt.timezone.utc)
    t0 = time.monotonic()
    arts = artist_summaries(state)
    snapshots = (snap for _, snap in iter_raw(state.raw / "homepage"))
    episodes = (ep for _, ep in iter_raw(state.raw / "episodes"))
    due = due_recrawls(arts, itertools.chain(
        homepage_triggers(arts, snapshots), played_triggers(arts, episodes),
        reviewed_triggers(arts), age_triggers(arts, now)))
    old, state.recrawl = state.recrawl, {}
    for slug, d in sorted(due.items()):
        since = (old.get(slug) or {}).get("since") or now_iso()  # when it first became due
        state.recrawl[slug] = {"since": since, "reasons": sorted(d["reasons"]), "triggered": d["triggered"]}
    rechecked = recheck_missing(state, now)
    state.save()

    if verbose:
        counts = collections.Counter(r for d in state.recrawl.values() for r in d["reasons"])
        trig = sum(1 for d in state.recrawl.values() if d["triggered"])
        print(f"Recrawls due: {len(state.recrawl)} ({trig} triggered, {len(state.recrawl) - trig} age only) "
              f"from {len(arts)} saved artists; " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
              + (f"; {rechecked} old 404s queued for a recheck" if rechecked else "")
              + f" [{time.monotonic() - t0:.0f}s]", flush=True)
    return state.recrawl


# --- Artists ----------------------------------------------------------------

def artist_worklist(state, mode):
    """Yields (slug, kind) in fetch order: triggered recrawls, new artists, age refreshes.

    The new-artist step reads the live queue, so artists discovered during the run are
    fetched in the same run (before the age refreshes). Each slug is tried once a run."""
    rec = sorted(state.recrawl.items(), key=lambda kv: kv[1].get("since") or "")
    triggered = [s for s, d in rec if d.get("triggered")]
    aged = [s for s, d in rec if not d.get("triggered")]
    tried = set()
    if mode != "none":
        for s in triggered:
            tried.add(s)
            yield s, "recrawl"
    if mode != "only":
        while True:
            s = next((s for s in state.queue if s not in tried), None)
            if s is None:
                break
            tried.add(s)
            yield s, "new"
    if mode != "none":
        for s in aged:
            if s not in tried:
                tried.add(s)
                yield s, "recrawl"


def save_artist(state, slug, url, html, old):
    """Save a fetched artist page: the raw record, a history entry for what the new copy
    no longer shows (when it replaces `old`), and the artists it links to queued.
    Returns how many were queued. PageFormatError if the page isn't the artist's."""
    props, meta = extract_artist(html, slug)
    new = {"crawledAt": now_iso(), "url": url, **meta, "pageProps": clean_page_props(props)}
    history.record_fetch(state.raw, slug, old, new)  # before overwriting `old`
    write_json(state.artist_path(slug), new)
    for done in (state.queue, state.recrawl, state.failed):
        done.pop(slug, None)
    added = state.enqueue(artist_slugs(props) - {slug}, f"artist:{slug}")
    state.save()
    return added


def record_missing_artist(state, slug, old):
    """The artist's page is a 404. A saved artist keeps its record, with the 404 in its
    history (the build leaves it out); one never saved is noted as missing."""
    state.queue.pop(slug, None)
    state.recrawl.pop(slug, None)
    if old:
        history.record_gone(state.raw, slug, old)
    else:
        state.missing_artists[slug] = now_iso()
    state.save()


def cmd_artists(state, fetcher, args):
    if args.recrawl != "none":
        plan_recrawls(state)
    n_new = len(state.queue) if args.recrawl != "only" else 0
    n_rec = len(state.recrawl) if args.recrawl != "none" else 0
    print(f"{n_new} new artists queued, {n_rec} recrawls due; artists found during the run "
          f"are fetched in this run too", flush=True)
    work = artist_worklist(state, args.recrawl)
    batch = Batch(args.limit, args.max_hours)
    saved = refreshed = 0
    for slug, kind in work:
        if not batch.more():
            break
        path = state.artist_path(slug)
        if kind == "new" and path.exists():
            state.queue.pop(slug, None)
            continue
        if kind == "recrawl" and slug not in state.recrawl:
            continue
        if state.failed.get(slug, {}).get("count", 0) >= MAX_ATTEMPTS_PER_ITEM:
            continue  # set aside; see `status`
        url = ARTIST_URL.format(slug=slug)
        why = ",".join(state.recrawl[slug]["reasons"]) if kind == "recrawl" else "new"
        label = f"[{batch.done + 1}] {slug} ({why})"
        try:
            old = read_json(path) if path.exists() else None
            history.load_history(state.raw, slug)  # so the write after fetching can't fail
        except RawFileError as e:
            # Fetching would replace raw data that can't be rebuilt: left for a person to
            # look at. Not the site's failure, so the run carries on (review C7).
            n = state.record_failure(slug, e)
            state.save()
            print(f"{label}: skipped ({n}x), a saved file can't be read: {e}. "
                  f"Move it aside to fetch this artist again.", flush=True)
            continue
        try:
            html = fetcher.get(url)
            if html is None:
                record_missing_artist(state, slug, old)
                batch.ok()
                print(f"{label}: 404{' (page removed; noted in history)' if old else ''}", flush=True)
                continue
            added = save_artist(state, slug, url, html, old)
            batch.ok()
            if old:
                refreshed += 1
                e = history.load_history(state.raw, slug)["fetches"][-1]
                note = (f"{len(e.get('droppedTracks') or [])} tracks and {len(e.get('droppedReviews') or [])} "
                        f"reviews dropped off" + (f", changed {', '.join(e['changed'])}" if e.get("changed") else ""))
                print(f"{label}: refreshed, {note}; {added} new artists queued", flush=True)
            else:
                saved += 1
                print(f"{label}: saved, {added} new artists queued ({len(state.queue)} left)", flush=True)
        # Only the site's failures count against an item and towards stopping the run:
        # anything else is a bug here, so it stops the run with a traceback (main saves
        # the state first). robots.txt refusing a URL also ends the run (in main).
        except (FetchError, PageFormatError) as e:
            if getattr(e, "stop_run", False):
                raise
            n = state.record_failure(slug, e)
            state.save()
            print(f"{label}: FAILED ({n}x) {e!r}", flush=True)
            if not batch.fail():
                break
    state.save()
    print(f"Done: {saved} new artists saved, {refreshed} refreshed. "
          f"Queue now {len(state.queue)}, recrawls due {len(state.recrawl)}.")


# --- Offline commands -------------------------------------------------------

def cmd_due(state, args):
    plan_recrawls(state)
    items = sorted(state.recrawl.items(), key=lambda kv: (not kv[1]["triggered"], kv[1]["since"]))
    for slug, d in items[:args.show or 0]:
        print(f"  {slug}: {', '.join(d['reasons'])} (due since {d['since'][:10]})")


def cmd_rebuild(state, args):
    """Recreate the queue from the raw files: every artist they refer to that isn't
    saved and hasn't 404'd. Keeps 404 and failure records."""
    saved = state.saved_artists()
    old = state.queue
    state.queue = {}
    sources = [("homepage", "homepage"), ("episodes", "episode"), ("artists", "artist")]
    for folder, kind in sources:
        n = 0
        for p, rec in iter_raw(state.raw / folder):
            via = f"{kind}:{p.stem}" if kind != "episode" else f"episode:{p.parent.name}/{p.stem}"
            for slug in artist_slugs(rec) - saved:
                if slug not in state.missing_artists and slug not in state.queue:
                    state.queue[slug] = old.get(slug) or {"found": now_iso(), "via": via}
            n += 1
        print(f"  scanned {n} {folder} files")
    state.save()
    print(f"Queue rebuilt: {len(state.queue)} artists (was {len(old)}).")


def cmd_status(state, args):
    saved = state.saved_artists()
    episodes = list((state.raw / "episodes").rglob("*.json"))
    print(f"Artists saved:   {len(saved)}")
    print(f"Artists queued:  {len(state.queue)}")
    trig = sum(1 for d in state.recrawl.values() if d.get("triggered"))
    print(f"Recrawls due:    {len(state.recrawl)} ({trig} triggered) as of the last plan; "
          f"`py crawl.py due` replans")
    print(f"History files:   {len(list((state.raw / 'history').glob('*.json')))}")
    print(f"Episodes saved:  {len(episodes)}")
    sm = latest(state.raw / "sitemap")
    if sm:
        _, todo = pending_episodes(state, args)
        shows = "default" if args.shows == DEFAULT_SHOWS else args.shows
        print(f"Episodes to go:  {len(todo)} (sitemap {sm.name}, --shows {shows})")
    else:
        print("Episodes to go:  unknown (no sitemap yet)")
    for group, below in state.exhausted.items():
        print(f"Skipped group:   {group} at id {below} and below (no plays found)")
    print(f"404s recorded:   {len(state.missing_artists)} artists, {len(state.missing_episodes)} episodes")
    stuck = {k: v for k, v in state.failed.items() if v.get("count", 0) >= MAX_ATTEMPTS_PER_ITEM}
    print(f"Failing:         {len(state.failed)} ({len(stuck)} set aside after {MAX_ATTEMPTS_PER_ITEM} tries)")
    for k, v in list(stuck.items())[:10]:
        print(f"  {k}: {v.get('error')}")
    hours = (len(state.queue) + len(state.recrawl) + (len(todo) if sm else 0)) * (args.delay + 1.5) / 3600
    print(f"Time for what's left now: about {hours:.0f} hours at {args.delay:.0f}s+ per request")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["status", "rebuild", "due", "sitemap", "homepage", "episodes", "artists"])
    ap.add_argument("--raw", default=str(common.RAW), help="raw data folder (default data/raw)")
    ap.add_argument("--state", default=str(common.STATE),
                    help="state file (default data/state/crawl.json)")
    ap.add_argument("--delay", type=float, default=15.0, help="minimum seconds between requests (min 15)")
    ap.add_argument("--contact", default="", help="contact URL or email for the User-Agent")
    ap.add_argument("--limit", type=int, default=None, help="stop after this many requests")
    ap.add_argument("--max-hours", type=float, default=None, help="stop after this many hours")
    ap.add_argument("--shows", default=DEFAULT_SHOWS,
                    help="episodes: sitemap groups to fetch, comma-separated 'program/show' or "
                         "'program', or 'all' (default: Tops and the genre shows, which have tracklists)")
    ap.add_argument("--recrawl", choices=["first", "none", "only"], default="first",
                    help="artists: 'first' (default) plans recrawls and does triggered ones before "
                         "new artists and age refreshes after; 'none' fetches new artists only; "
                         "'only' does recrawls only")
    ap.add_argument("--show", type=int, default=20, help="due: how many due artists to list")
    args = ap.parse_args()

    try:
        if args.command == "status":  # reads only, so it runs beside a crawl
            return cmd_status(State(args.raw, args.state), args)
        with CrawlLock(Path(args.state).with_suffix(".lock")):
            run_command(args)
    except Abort as e:  # StateFileError too
        sys.exit(str(e))


def run_command(args):
    state = State(args.raw, args.state)  # read inside the lock: no other run is changing it
    if args.command == "rebuild":
        return cmd_rebuild(state, args)
    if args.command == "due":
        return cmd_due(state, args)

    fetcher = Fetcher(args.delay, user_agent("crawl", args.contact))
    commands = {"sitemap": cmd_sitemap, "homepage": cmd_homepage,
                "episodes": cmd_episodes, "artists": cmd_artists}
    try:
        commands[args.command](state, fetcher, args)
    except KeyboardInterrupt:
        state.save()
        print("\nStopped; progress saved. Run the same command again to carry on.")
    except (RobotsDisallowed, FetchError) as e:
        state.save()
        raise Abort(f"Stopped: {e}. Progress saved.") from e
    except BaseException:
        state.save()  # then the traceback: a bug, not the site
        raise
    finally:
        print(f"{fetcher.requests} requests made.")


if __name__ == "__main__":
    main()
