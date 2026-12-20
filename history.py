"""Per-artist fetch history, kept beside the raw artist records.

Recrawling an artist overwrites data/raw/artists/<slug>.json, and the site only shows an
artist's 3 chosen tracks and newest 20 reviews. So each fetch also appends an entry to
data/raw/history/<slug>.json, recording what the new fetch no longer shows. That makes
the history raw data too: it can't be rebuilt once the old record is overwritten.

An entry:
    crawledAt, status (200 or 404), lastModified (from the profile)
    tracks, reviewsTotal, reviewsByUserTotal     counts as shown on that fetch
    changed          profile fields that differ from the previous fetch
    droppedTracks    tracks shown before but not now: id, title, uploadedOn, playedOn, genres
    droppedReviews   reviews on the artist's tracks no longer in the newest 20: id,
                     reviewedOn, trackId, reviewerType, reviewer (slug, artists only)
    droppedReviewsByUser   reviews the artist wrote that dropped off: id, reviewedOn,
                     trackId, artist (the reviewed artist's slug)
No review text, ratings or fans' names are kept here.
"""
import re
from pathlib import Path

import common
from common import RawFileError, check_slug, now_iso, read_json, write_json

# Profile fields worth noting when they change between fetches.
WATCHED_FIELDS = ["profileName", "region", "stateId", "genres", "tags", "soundsLike", "summary",
                  "bio", "members", "artistPick", "favouriteArtists", "currentlyLoving", "image"] + \
                 [f"socialLinks{k}" for k in ("AppleMusic", "Bandcamp", "Facebook", "Instagram", "Soundcloud",
                                              "Spotify", "Tiktok", "Twitter", "Website", "Youtube")]


def history_path(raw, slug):
    return Path(raw) / "history" / f"{check_slug(slug)}.json"


def load_history(raw, slug):
    """The artist's history; RawFileError if the file is there but can't be read, so a
    write never replaces history that can't be rebuilt."""
    p = history_path(raw, slug)
    if p.exists():
        return read_json(p)
    return {"slug": slug, "fetches": []}


def read_history(raw, slug):
    """For reading only: an unreadable history is reported and treated as empty."""
    try:
        return load_history(raw, slug)
    except RawFileError as e:
        print(f"  ignoring unreadable history {e}", flush=True)
        return {"slug": slug, "fetches": []}


def norm_title(t):
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())


def shown_tracks(rec):
    p = common.profile(rec)
    pick = p.get("artistPick")
    pick = pick if isinstance(pick, list) else [pick] if pick else []
    seen, out = set(), []
    for t in (p.get("tracks") or []) + pick:
        if isinstance(t, dict) and t.get("id") and t["id"] not in seen:
            seen.add(t["id"])
            out.append(t)
    return out


def _track_summary(t):
    return {"id": t.get("id"), "title": (t.get("title") or "").strip(), "uploadedOn": t.get("uploadedOn"),
            "playedOn": t.get("playedOn") or [], "genres": t.get("genres") or []}


def _review_summary(r):
    rv = r.get("reviewer") or {}
    out = {"id": r.get("id"), "reviewedOn": r.get("reviewedOn"), "trackId": (r.get("track") or {}).get("id"),
           "reviewerType": rv.get("userType")}
    if rv.get("userType") == "artist":
        out["reviewer"] = rv.get("slug")
    return out


def _review_by_user_summary(r):
    t = r.get("track") or {}
    return {"id": r.get("id"), "reviewedOn": r.get("reviewedOn"), "trackId": t.get("id"),
            "artist": (t.get("artist") or {}).get("slug")}


def fetch_entry(old, new):
    """History entry for fetching `new`, compared with the previous record `old` (or None)."""
    p = common.profile(new)
    entry = {"crawledAt": (new or {}).get("crawledAt") or now_iso(), "status": 200,
             "lastModified": p.get("lastModified"), "tracks": len(shown_tracks(new)),
             "reviewsTotal": common.review_total(new, "reviewsOnArtist"),
             "reviewsByUserTotal": common.review_total(new, "reviewsByUser")}
    if old:
        op = common.profile(old)
        entry["changed"] = [f for f in WATCHED_FIELDS if op.get(f) != p.get(f)]
        now_ids = {t["id"] for t in shown_tracks(new)}
        entry["droppedTracks"] = [_track_summary(t) for t in shown_tracks(old) if t["id"] not in now_ids]
        for key, out, summary in (("reviewsOnArtist", "droppedReviews", _review_summary),
                                  ("reviewsByUser", "droppedReviewsByUser", _review_by_user_summary)):
            now_r = {r.get("id") for r in common.reviews(new, key)}
            entry[out] = [summary(r) for r in common.reviews(old, key) if r.get("id") not in now_r]
    return entry


def _drop_unsaved(h, old):
    """The history entry is written before the record (the safer order for raw data), so
    a run stopped between the two leaves an entry for a fetch that was never saved: its
    crawledAt isn't the saved record's. The next entry compares against the saved record,
    covering the same changes, so the stray one goes rather than report them twice
    (review C5)."""
    f = h["fetches"]
    if old and f and f[-1].get("status") == 200 and f[-1].get("crawledAt") != old.get("crawledAt"):
        f.pop()


def record_fetch(raw, slug, old, new):
    """Append the entry for a successful fetch. Seeds the file from `old` if needed."""
    h = load_history(raw, slug)
    _drop_unsaved(h, old)
    if old and not h["fetches"]:
        h["fetches"].append(fetch_entry(None, old))  # a record from before history files
    h["fetches"].append(fetch_entry(old, new))
    write_json(history_path(raw, slug), h)


def record_gone(raw, slug, old):
    """Append a 404 entry: the artist's page no longer exists."""
    h = load_history(raw, slug)
    _drop_unsaved(h, old)
    if old and not h["fetches"]:
        h["fetches"].append(fetch_entry(None, old))  # a record from before history files
    h["fetches"].append({"crawledAt": now_iso(), "status": 404})
    write_json(history_path(raw, slug), h)


def is_gone(history):
    f = history.get("fetches") or []
    return bool(f) and f[-1].get("status") == 404


def known(rec, history):
    """What we know an artist has: track ids, normalised titles and review ids, from the
    current record plus everything history says has dropped off."""
    tracks = {t["id"] for t in shown_tracks(rec)}
    titles = {norm_title(t.get("title")) for t in shown_tracks(rec)}
    reviews = {r.get("id") for r in common.reviews(rec, "reviewsOnArtist")}
    for f in (history or {}).get("fetches") or []:
        for t in f.get("droppedTracks") or []:
            tracks.add(t.get("id"))
            titles.add(norm_title(t.get("title")))
        for r in f.get("droppedReviews") or []:
            reviews.add(r.get("id"))
    titles.discard("")
    return {"tracks": tracks, "titles": titles, "reviews": reviews}
