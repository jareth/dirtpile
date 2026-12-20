"""Build the explore index from the raw files (no network access).

Reads data/raw/artists, data/raw/history, data/raw/homepage and data/raw/episodes, and
writes the files site/ loads (see write_site):
  data/build/home.json                  regions, styles, artist names; loaded first
  data/build/<version>/core.json        one row per artist, for exploring
  data/build/<version>/details/NN.json  summaries, links and related artists, in 256 shards

Usage:
  py build.py
  py build.py --show SLUG     print one artist's document and related links

The index never contains fans' names, review text or star ratings. An artist-to-artist
review link names both artists and nothing else (see readme, Reviews).
"""

import argparse
import collections
import difflib
import glob
import json
import math
import os
import re
import shutil
import sys
import urllib.parse
from datetime import datetime, timezone

import history
from page_data import ARTIST_URL_RE, is_slug

# From the project folder, not the current one: run from elsewhere, relative paths found
# no artists and wrote an empty build that deploy.py would have published (review K5).
ROOT = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "data", "build")
UNEARTHED = "https://www.abc.net.au/triplejunearthed/artist/"

RELATED_PER_ARTIST = 24
INFERRED_PER_ARTIST = 12
REVIEW_FADE_DAYS = 21  # how fast a review stops counting towards freshness
REVIEW_WEIGHT = 4.0  # direct links: one artist reviewed, or named, the other

GENRE_NAMES = {"r_b": "R&B", "hip_hop": "Hip Hop", "edm": "EDM"}

# Related-artist reasons, stored as [code] or [code, text]; the site words them (see
# REASONS in site/app.js and reason_text below). "This" is the artist whose list it is.
R_REVIEWED, R_REVIEWED_BY, R_SAYS_LIKE, R_CITED_BY, R_SHARED_REF, R_SHARED_TAG, R_GENRE = range(7)
SHARDS = 256  # artist detail files; an artist page loads one
KEEP_VERSIONS = 2  # build folders kept, so a page open during a rebuild still works
HOME_FRESH = 8  # artists in the home page's fresh list

# Fields of each row in core.json, in order: what the explore list and cards need.
CORE_FIELDS = ["slug", "name", "region", "state", "genres", "tags", "inferred", "latestUpload",
               "lastReviewed", "reviews", "reviews30", "reviewBuzz", "plays", "plays90", "lastPlayed"]
DETAIL_FIELDS = ["summary", "soundsLike", "links"]  # in the site's detail shards

# Search synonyms for regions: alternative and Indigenous place names.
REGION_ALIASES = {
    "Melbourne": ["Naarm"],
    "Brisbane": ["Meanjin", "Magandjin"],
    "Sydney": ["Warrang", "Gadi"],
    "Perth": ["Boorloo"],
    "Adelaide": ["Tarntanya", "Kaurna Yarta"],
    "Hobart": ["nipaluna"],
    "Darwin": ["Garramilla"],
    "Canberra": ["Ngunnawal", "Kambera"],
    "Newcastle": ["Mulubinba"],
    "Alice Springs": ["Mparntwe"],
}

STATES = {"nsw": "NSW", "vic": "VIC", "qld": "QLD", "wa": "WA", "sa": "SA",
          "tas": "TAS", "nt": "NT", "act": "ACT"}

# Tag spellings mapped to one canonical form (after lowercasing and hyphens to spaces).
TAG_SYNONYMS = {
    "rnb": "r&b", "r and b": "r&b", "r n b": "r&b", "randb": "r&b",
    "hiphop": "hip hop", "hip hop rap": "hip hop",
    "singersongwriter": "singer songwriter", "singer songwriters": "singer songwriter",
    "songwriter": "singer songwriter", "singers": "singer songwriter",
    "ukg": "uk garage", "dnb": "drum and bass", "d&b": "drum and bass",
    "drum n bass": "drum and bass", "drum & bass": "drum and bass",
    "alt": "alternative", "alt rock": "alternative rock", "alt pop": "alternative pop",
    "lofi": "lo fi", "electronica": "electronic", "edm": "electronic dance",
    "hyper pop": "hyperpop", "dreampop": "dream pop", "postpunk": "post punk",
    "emo rap": "emo rap", "metal core": "metalcore", "deathcore": "deathcore",
}

# Tags that are about place rather than sound. They'd link artists by geography, which
# the region filter already covers.
PLACE_WORDS = {"australia", "australian", "aussie", "aus", "oz", "local"}


LINK_SLASHES_RE = re.compile(r"(?i)(https?):/{0,3}\s*")
HOST_RE = re.compile(r"(?i)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}")


def web_link(value):
    """An artist's own link as a clean http(s) URL, or None. The page renders it as an
    href, so only http and https with a real host name are kept (no javascript:, data:,
    user:pass@, or ports). Typos in the slashes are repaired ("https:/www.x.com",
    "http:x.com", "https:// x.com"), since the artist clearly meant the link; anything
    with spaces left in it (two links pasted together) is dropped."""
    if not isinstance(value, str):
        return None
    value = LINK_SLASHES_RE.sub(lambda m: m.group(1).lower() + "://", value.strip(), count=1)
    try:
        parts = urllib.parse.urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not HOST_RE.fullmatch(parts.netloc) \
            or any(c.isspace() or c in '"<>\\`' for c in value):
        return None
    return value


def norm_space(s):
    return re.sub(r"\s+", " ", s).strip()


def split_list(text):
    """Split a free-text list (tags, Sounds Like) into items."""
    if not text:
        return []
    if isinstance(text, list):
        text = ",".join(x if isinstance(x, str) else x.get("name", "") for x in text)
    return [x for x in (norm_space(p) for p in re.split(r"[,;/|\n]+", text)) if x]


# Lead-in words people put before their Sounds Like list.
REF_PREFIX_RE = re.compile(
    r"^(for fans of|fans of|ffo|sounds like|similar to|think|influences?|inspired by|a mix of)\b\s*[:\-]?\s*",
    re.I)


def build_place_words(regions):
    words = set(PLACE_WORDS)
    for region, state in regions:
        words.add(region.lower())
        words.add(state)
        for alias in REGION_ALIASES.get(region, []):
            words.add(alias.lower())
    words.update(s.lower() for s in STATES)
    return words


def is_place_tag(t, place_words):
    """True for tags about a place, including hashtag forms like 'sunshinecoastmusic'."""
    if t in place_words:
        return True
    squashed = t.replace(" ", "")
    return any(len(w) >= 5 and w not in PLACE_WORDS and w.replace(" ", "") in squashed
               for w in place_words)


def norm_tag(tag, place_words):
    t = tag.lower().lstrip("#").strip(" .!-'\"")
    t = norm_space(t.replace("-", " ").replace("_", " "))
    t = TAG_SYNONYMS.get(t, t)
    if not t or len(t) > 30 or len(t.split()) > 4 or is_place_tag(t, place_words):
        return None
    if t.replace(" ", "") in TAG_SYNONYMS:
        t = TAG_SYNONYMS[t.replace(" ", "")]
    return t


JOIN_RE = re.compile(r"\s+(?:and|&)\s+", re.I)


def joined_ref_splitter(raw_refs, saved_names):
    """Returns split(name) for Sounds Like entries that join acts with "and" or "&"
    ("Adele and Reneé Rapp"). Band names ("Catfish and the Bottlemen", "Boy & Bear") have
    parts nobody cites alone, so an entry is split when either:
      1. every part is cited on its own by some artist, or
      2. a part of 3+ letters is cited on its own by 2+ artists, and every part nobody
         cites alone is 2+ words and doesn't start with "the" ("Anna Kendrick & Fleetwood
         Mac" splits; "Angus and Julia Stone", "Eliza & The Delusionals" don't).
    Kept whole: entries cited as a whole by 2+ artists ("Nick Cave & The Bad Seeds") and
    names of saved Unearthed artists."""
    alone = collections.Counter(k for names in raw_refs.values()
                                for k in {ref_key(n) for n in names if not JOIN_RE.search(n)})
    whole = collections.Counter(k for names in raw_refs.values()
                                for k in {ref_key(n) for n in names if JOIN_RE.search(n)})

    def split(name):
        if not JOIN_RE.search(name):
            return [name]
        k = ref_key(name)
        parts = [p.strip(" .!") for p in JOIN_RE.split(name)]
        if whole[k] >= 2 or k in saved_names:
            return [name]
        if all(alone[ref_key(p)] for p in parts):
            return parts
        known = [p for p in parts if alone[ref_key(p)]]
        unknown = [p for p in parts if not alone[ref_key(p)]]
        if (any(alone[ref_key(p)] >= 2 and len(ref_key(p)) >= 3 for p in known)
                and all(len(p.split()) >= 2 and not p.lower().startswith("the ") for p in unknown)):
            return parts
        return [name]
    return split


def ref_key(name):
    """Key for a Sounds Like name: lowercase, no leading 'the', letters and digits only."""
    k = name.lower().strip(" .!'\"")
    k = re.sub(r"^the\s+", "", k)
    k = k.replace("&", "and")
    return re.sub(r"[^a-z0-9]+", "", k)


def merge_typos(counter):
    """Map rare keys onto a common key that is a near-identical spelling."""
    keys = sorted(counter, key=lambda k: -counter[k])
    buckets = collections.defaultdict(list)
    alias = {}
    for k in keys:
        if len(k) < 6:
            continue
        bucket = buckets[k[:2]]
        match = difflib.get_close_matches(k, bucket, n=1, cutoff=0.9)
        if match:
            alias[k] = match[0]
        else:
            bucket.append(k)
    return alias


def genre_name(code):
    return GENRE_NAMES.get(code, code.replace("_", " ").title())


def parse_date(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def review_dates(reviews, dropped=(), homepage=()):
    """Dates of every review we know of for an artist, each counted once.

    reviews:  the saved page's newest 20; duplicates (same reviewer, track and text posted
              twice) are skipped
    dropped:  reviews that later fell off the page (history), as {id, reviewedOn}
    homepage: the artist's reviews seen in homepage snapshots (full review objects)
    """
    seen, by_id = set(), {}
    for r in list(reviews) + list(homepage):
        key = ((r.get("reviewer") or {}).get("id"), (r.get("track") or {}).get("id"), r.get("body"))
        if key in seen or r.get("id") in by_id:
            continue
        seen.add(key)
        by_id[r.get("id")] = parse_date(r.get("reviewedOn"))
    for r in dropped:
        by_id.setdefault(r.get("id"), parse_date(r.get("reviewedOn")))
    return [d for d in by_id.values() if d]


def day(dt):
    return dt.date().isoformat() if dt else None


def load_artists():
    """slug -> pageProps, and slug -> fetch history. Artists whose page has gone (404 on
    the last fetch) are left out."""
    artists, histories, gone = {}, {}, set()
    for path in glob.glob(os.path.join(RAW, "artists", "*.json")):
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        pp = rec.get("pageProps") or {}
        p = pp.get("profile") or {}
        if not is_slug(p.get("slug")):
            continue
        h = history.load_history(RAW, p["slug"])
        if history.is_gone(h):
            gone.add(p["slug"])
            continue
        artists[p["slug"]] = pp
        histories[p["slug"]] = h
    return artists, histories, gone


def load_homepage():
    """From every homepage snapshot, per artist slug: tracks {id: track} and reviews
    {id: review}. These keep freshness current between artist fetches."""
    tracks = collections.defaultdict(dict)
    reviews = collections.defaultdict(dict)
    for path in sorted(glob.glob(os.path.join(RAW, "homepage", "*.json"))):
        with open(path, encoding="utf-8") as f:
            snap = json.load(f)
        ts = snap.get("tracksShowcase") or {}
        totd = ts.get("trackOfTheDay")
        for t in (ts.get("discoverTracks") or []) + (ts.get("popularTracks") or []) + \
                ([totd] if isinstance(totd, dict) else []):
            slug = (t.get("artist") or {}).get("slug")
            if is_slug(slug) and t.get("id"):
                tracks[slug][t["id"]] = t
        for r in (snap.get("reviewsShowcase") or {}).get("reviews") or []:
            slug = ((r.get("track") or {}).get("artist") or {}).get("slug")
            if is_slug(slug) and r.get("id"):
                reviews[slug][r["id"]] = r
    return tracks, reviews


def load_airplay():
    """Plays per artist slug from episode tracklists, deduplicated by episode."""
    plays = collections.defaultdict(list)  # slug -> [(date, title)]
    names = {}
    seen = set()
    for path in glob.glob(os.path.join(RAW, "episodes", "*", "*.json")):
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        if rec.get("episodeId") in seen:
            continue
        seen.add(rec.get("episodeId"))
        doc = (rec.get("data") or {}).get("documentProps") or {}
        tl = doc.get("tracklistPrepared") or {}
        when = parse_date(tl.get("from") or (doc.get("datelinePrepared") or {}).get("publishedDate"))
        for item in tl.get("items") or []:
            m = ARTIST_URL_RE.search(item.get("unearthedUrl") or "")
            if not m or not is_slug(m.group(1)):
                continue
            plays[m.group(1)].append((when, item.get("title")))
            names.setdefault(m.group(1), item.get("artist"))
    return plays, names, len(seen)


def build(now=None):
    now = now or datetime.now(timezone.utc)
    artists, histories, gone = load_artists()
    home_tracks, home_reviews = load_homepage()
    plays, play_names, n_episodes = load_airplay()
    regions = {(pp["profile"].get("region"), pp["profile"].get("stateId"))
               for pp in artists.values() if pp["profile"].get("region")}
    place_words = build_place_words(regions)

    # --- Tags and Sounds Like, normalised -------------------------------------------
    tags, refs, ref_display = {}, {}, collections.defaultdict(collections.Counter)
    raw_refs = {slug: [REF_PREFIX_RE.sub("", n).strip() for n in split_list(pp["profile"].get("soundsLike"))]
                for slug, pp in artists.items()}
    split_joined = joined_ref_splitter(raw_refs, {ref_key(pp["profile"].get("profileName") or "")
                                                  for pp in artists.values()})
    for slug, pp in artists.items():
        p = pp["profile"]
        own = ref_key(p.get("profileName") or "")
        tags[slug] = {t for t in (norm_tag(x, place_words) for x in split_list(p.get("tags")))
                      if t and ref_key(t) != own}
        rs = set()
        for name in (x for n in raw_refs[slug] for x in split_joined(n)):
            k = ref_key(name)
            if len(k) >= 2:
                rs.add(k)
                ref_display[k][name.strip(" .")] += 1
        refs[slug] = rs
    ref_df = collections.Counter(k for rs in refs.values() for k in rs)
    alias = merge_typos(ref_df)
    for slug in refs:
        refs[slug] = {alias.get(k, k) for k in refs[slug]}
    for k, target in alias.items():
        ref_display[target].update(ref_display.pop(k, {}))
    ref_df = collections.Counter(k for rs in refs.values() for k in rs)
    ref_name = {k: c.most_common(1)[0][0] for k, c in ref_display.items()}

    tag_df = collections.Counter(t for ts in tags.values() for t in ts)
    genres = {slug: list(pp["profile"].get("genres") or []) for slug, pp in artists.items()}
    n = max(1, len(artists))

    def idf(df):
        return math.log(1 + n / df)

    # Sounds Like names that are themselves Unearthed artists we've saved.
    name_to_slug = {}
    for slug, pp in artists.items():
        k = ref_key(pp["profile"].get("profileName") or "")
        if len(k) >= 4:
            name_to_slug.setdefault(k, slug)

    # --- Style terms ------------------------------------------------------------------
    # A reference act inherits the tags of the artists who cite it; an artist then gets
    # inferred style terms from its references (excluding its own contribution).
    ref_tag = collections.defaultdict(collections.Counter)
    ref_tagged = collections.Counter()
    for slug in artists:
        if not tags[slug]:
            continue
        for k in refs[slug]:
            ref_tagged[k] += 1
            ref_tag[k].update(tags[slug])

    def inferred_terms(slug):
        scores, via = collections.Counter(), {}
        own = tags[slug]
        for k in sorted(refs[slug]):  # sorted, so ties pick the same reference every build
            others = ref_tagged[k] - (1 if own else 0)
            if others < 2:  # one other artist is too thin to say what a reference means
                continue
            for t, c in ref_tag[k].items():
                c -= 1 if t in own else 0
                if c <= 0 or t in own:
                    continue
                share = c / others * (others / (others + 1))  # smoothed for few citers
                if c < 2:
                    continue
                if share > scores[t]:
                    scores[t] = share
                    via[t] = ref_name.get(k, k)
        return [{"term": t, "weight": round(w, 3), "via": via[t]}
                for t, w in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:INFERRED_PER_ARTIST]
                if w >= 0.25]

    # --- Review links between artists -------------------------------------------------
    review_links = collections.defaultdict(set)  # reviewer slug -> reviewed slugs
    stub_names = {}
    for slug, pp in artists.items():
        for r in (pp.get("reviewsOnArtist") or {}).get("reviews") or []:
            rv = r.get("reviewer") or {}
            if rv.get("userType") == "artist" and is_slug(rv.get("slug")) and rv["slug"] != slug:
                review_links[rv["slug"]].add(slug)
                stub_names.setdefault(rv["slug"], (rv.get("profileName") or "").strip())
        for r in (pp.get("reviewsByUser") or {}).get("reviews") or []:
            a = ((r.get("track") or {}).get("artist") or {})
            if is_slug(a.get("slug")) and a["slug"] != slug:
                review_links[slug].add(a["slug"])
                stub_names.setdefault(a["slug"], (a.get("profileName") or "").strip())
        # Reviews that have since dropped off either page (history) still link the artists.
        for f in histories[slug].get("fetches") or []:
            for r in f.get("droppedReviews") or []:
                if is_slug(r.get("reviewer")) and r["reviewer"] != slug:
                    review_links[r["reviewer"]].add(slug)
            for r in f.get("droppedReviewsByUser") or []:
                if is_slug(r.get("artist")) and r["artist"] != slug:
                    review_links[slug].add(r["artist"])
    for slug, rs in home_reviews.items():
        for r in rs.values():
            rv = r.get("reviewer") or {}
            if rv.get("userType") == "artist" and is_slug(rv.get("slug")) and rv["slug"] != slug:
                review_links[rv["slug"]].add(slug)
                stub_names.setdefault(rv["slug"], (rv.get("profileName") or "").strip())

    def name_of(slug):
        if slug in artists:
            return (artists[slug]["profile"].get("profileName") or slug).strip()
        return stub_names.get(slug) or play_names.get(slug) or slug

    # --- Related artists ----------------------------------------------------------------
    by_tag, by_ref = collections.defaultdict(set), collections.defaultdict(set)
    cited_by = collections.defaultdict(set)  # saved artist -> artists naming it in Sounds Like
    by_genres = collections.defaultdict(list)
    for slug in sorted(artists):
        if genres[slug]:
            by_genres[frozenset(genres[slug])].append(slug)
        for k in refs[slug]:
            target = name_to_slug.get(k)
            if target and target != slug:
                cited_by[target].add(slug)
        for t in tags[slug]:
            by_tag[t].add(slug)
        for k in refs[slug]:
            by_ref[k].add(slug)

    reviewed_by = collections.defaultdict(set)
    for reviewer, targets in review_links.items():
        for t in targets:
            reviewed_by[t].add(reviewer)
    genre_words = {g for gs in genres.values() for g in gs} | \
        {genre_name(g).lower() for gs in genres.values() for g in gs}

    def related(slug):
        """Score other artists. Direct links (reviews, naming each other in Sounds Like)
        count in full; shared references and tags are scaled by genre overlap, so a shared
        mood tag alone doesn't link a folk singer to a hardcore band."""
        cand = collections.defaultdict(lambda: {"direct": 0.0, "soft": 0.0, "reasons": []})

        def add(other, code, score, arg, direct):
            c = cand[other]
            c["direct" if direct else "soft"] += score
            c["reasons"].append([code, arg] if arg else [code])

        for other in review_links.get(slug, ()):
            add(other, R_REVIEWED, REVIEW_WEIGHT, None, True)
        for other in reviewed_by.get(slug, ()):
            if other != slug:
                add(other, R_REVIEWED_BY, REVIEW_WEIGHT, None, True)
        for k in refs[slug]:
            target = name_to_slug.get(k)
            if target and target != slug:
                add(target, R_SAYS_LIKE, REVIEW_WEIGHT, None, True)
        for other in cited_by.get(slug, ()):
            add(other, R_CITED_BY, REVIEW_WEIGHT, None, True)

        shared_refs = collections.defaultdict(list)
        for k in refs[slug]:
            for other in by_ref[k]:
                if other != slug:
                    shared_refs[other].append(k)
        for other, ks in shared_refs.items():
            ks.sort(key=lambda k: (ref_df[k], k))
            add(other, R_SHARED_REF, sum(idf(ref_df[k]) for k in ks) * 0.6,
                ", ".join(ref_name.get(k, k) for k in ks[:3]), False)

        shared_tags = collections.defaultdict(list)
        for t in tags[slug]:
            if tag_df[t] > n * 0.2 or t in genre_words:
                continue  # too common, or just repeats a genre
            for other in by_tag[t]:
                if other != slug:
                    shared_tags[other].append(t)
        for other, ts in shared_tags.items():
            ts.sort(key=lambda t: (tag_df[t], t))
            add(other, R_SHARED_TAG, sum(idf(tag_df[t]) for t in ts) * 0.4, ", ".join(ts[:4]), False)

        g = set(genres.get(slug, []))
        for other, c in cand.items():
            og = set(genres.get(other, []))
            j = len(g & og) / len(g | og) if g and og else 0.5  # unknown: neutral
            c["score"] = c["direct"] + c["soft"] * (0.3 + 0.7 * j) + j
        # Fallback for artists with few other links: same genre set exactly.
        if g and len(cand) < 5:
            for other in by_genres.get(frozenset(g), ())[:10]:
                if other != slug and other not in cand:
                    cand[other] = {"score": 1.0, "reasons": [
                        [R_GENRE, ", ".join(genre_name(x) for x in sorted(g))]]}
        out = []
        for other, c in cand.items():
            if not c["reasons"] or c["score"] < 1.0 or other in gone:
                continue
            out.append({"slug": other, "score": round(c["score"], 2), "reasons": c["reasons"]})
        out.sort(key=lambda x: (-x["score"], x["slug"]))  # ties by slug, so builds repeat
        return out[:RELATED_PER_ARTIST]

    # --- Artist documents ---------------------------------------------------------------
    docs = []
    for slug, pp in sorted(artists.items()):
        p = pp["profile"]
        tracks = p.get("tracks") or []
        fetches = histories[slug].get("fetches") or []
        # Every track we know of: shown now, shown on an earlier fetch, or on the homepage.
        known_tracks = tracks + [t for f in fetches for t in f.get("droppedTracks") or []] + \
            list(home_tracks.get(slug, {}).values())
        uploads = [d for d in (parse_date(t.get("uploadedOn")) for t in known_tracks) if d]
        played_on = sorted({s for t in tracks for s in (t.get("playedOn") or [])})
        pl = plays.get(slug, [])
        pl_dates = [d for d, _ in pl if d]
        reviews = (pp.get("reviewsOnArtist") or {})
        rv_dates = review_dates(reviews.get("reviews") or [],
                                [r for f in fetches for r in f.get("droppedReviews") or []],
                                list(home_reviews.get(slug, {}).values()))
        rv_ages = [(now - d).total_seconds() / 86400 for d in rv_dates]
        pick = (p.get("artistPick") or [None])[0] if isinstance(p.get("artistPick"), list) else p.get("artistPick")
        links = {k[len("socialLinks"):].lower(): u for k, v in p.items()
                 if k.startswith("socialLinks") and (u := web_link(v))}
        docs.append({
            "slug": slug,
            "name": (p.get("profileName") or slug).strip(),
            "region": p.get("region"),
            "state": STATES.get(p.get("stateId"), (p.get("stateId") or "").upper()),
            "genres": [genre_name(g) for g in genres[slug]],
            "tags": sorted(tags[slug], key=lambda t: (tag_df[t], t)),
            "soundsLike": sorted((ref_name.get(k, k) for k in refs[slug]), key=str.lower),
            "inferred": inferred_terms(slug),
            "summary": norm_space(p.get("summary") or "")[:300],
            "pick": (pick or {}).get("title", "").strip() or None,
            "latestUpload": day(max(uploads)) if uploads else None,
            "playedOn": played_on,
            "plays": len(pl),
            "plays90": sum(1 for d in pl_dates if (now - d).days < 90),
            "lastPlayed": day(max(pl_dates)) if pl_dates else None,
            "reviews": max((reviews.get("pagination") or {}).get("total") or 0, len(rv_dates)),
            "lastReviewed": day(max(rv_dates)) if rv_dates else None,
            "reviews30": sum(1 for a in rv_ages if a < 30),
            # Recent review activity: each review counts 1 when new, fading over about 3
            # weeks. From the page's newest 20, earlier fetches and homepage snapshots.
            "reviewBuzz": round(sum(math.exp(-max(a, 0) / REVIEW_FADE_DAYS) for a in rv_ages), 2),
            "links": links,
            "related": related(slug),
        })

    # Artists that only appear as review links: their name, nothing else.
    linked = {r["slug"] for d in docs for r in d["related"]} - set(artists)
    stubs = {s: name_of(s) for s in sorted(linked)}

    vocab = collections.Counter()
    for d in docs:
        vocab.update(d["tags"])
        vocab.update(g.lower() for g in d["genres"])
    region_count = collections.Counter((d["region"], d["state"]) for d in docs if d["region"])
    return {
        "builtAt": now.isoformat(timespec="seconds"),
        "counts": {"artists": len(docs), "stubs": len(stubs), "episodes": n_episodes, "gone": len(gone)},
        "airplayFrom": day(min((d for ps in plays.values() for d, _ in ps if d), default=None)),
        "regions": [{"region": r, "state": s, "aliases": REGION_ALIASES.get(r, []), "artists": c}
                    for (r, s), c in sorted(region_count.items())],
        "styles": [{"term": t, "artists": c} for t, c in vocab.most_common()],
        "artists": docs,
        "stubs": stubs,
    }


def reason_text(code, arg, this, other):
    """The sentence the site shows for a related-artist reason (site/app.js REASONS)."""
    return {R_REVIEWED: f"{this} reviewed {other}", R_REVIEWED_BY: f"{other} reviewed {this}",
            R_SAYS_LIKE: f"{this} say they sound like {other}", R_CITED_BY: f"{other} say they sound like {this}",
            R_SHARED_REF: f"both sound like {arg}", R_SHARED_TAG: f"both tagged {arg}",
            R_GENRE: f"same genres: {arg}"}[code]


def shard_of(slug):
    """Detail file for an artist: FNV-1a hash of the slug (same as shardOf in site/app.js)."""
    h = 0x811C9DC5
    for b in slug.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return f"{h % SHARDS:02x}"


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def freshness(d, now):
    """How fresh an artist is, about 0 to 4: as freshness() in site/app.js, which sorts
    the explore list with it. Keep the two the same, so the home page's fresh list is
    the top of the unfiltered explore list."""
    def days_ago(date):
        dt = datetime.fromisoformat(date).replace(tzinfo=timezone.utc)
        return (now - dt).total_seconds() / 86400
    upload = 2 * math.exp(-days_ago(d["latestUpload"]) / 60) if d["latestUpload"] else 0
    reviews = 2 * (1 - math.exp(-(d["reviewBuzz"] or 0) / 8))
    airplay = 0.05 * math.log1p(d["plays90"] or 0)
    return upload + reviews + airplay


class EmptyBuild(Exception):
    """The raw files gave no artists: nothing is written, so the last good build stays."""


def write_site(index):
    """Write the files the site loads, into a new folder per build:

      data/build/home.json                  regions and styles with counts, artist names
                                            for the start box, linked-only artists, the
                                            8 freshest artists, and which build folder
                                            to load
      data/build/<version>/core.json        one row per artist, CORE_FIELDS in order
      data/build/<version>/details/NN.json  summary, links and related artists, by shard

    home.json is written last, so a page never mixes files from two builds. Related
    artists point at core rows by position ([row, score x 100, reasons]); an artist
    with no saved page (linked-only) is given by slug instead. Refuses an index with no
    artists (EmptyBuild), so a bad run never replaces the last good build."""
    if not index.get("artists"):
        raise EmptyBuild(f"No artists in the index (raw folder {RAW}): not writing a build.")
    version = index["builtAt"].replace("-", "").replace(":", "")[:15]  # 20261220T101500
    folder = os.path.join(OUT, version)
    os.makedirs(os.path.join(folder, "details"), exist_ok=True)
    docs = index["artists"]
    row_of = {d["slug"]: i for i, d in enumerate(docs)}
    core_row = lambda d: [[[i["term"], round(i["weight"], 2), i["via"]] for i in d["inferred"]]
                          if f == "inferred" else d[f] for f in CORE_FIELDS]
    core = {"fields": CORE_FIELDS, "rows": [core_row(d) for d in docs]}
    core_text = compact(core)
    write_text(os.path.join(folder, "core.json"), core_text)
    shards = collections.defaultdict(dict)
    for d in docs:
        det = {f: d[f] for f in DETAIL_FIELDS if d[f]}
        det["related"] = [[row_of.get(r["slug"], r["slug"]), round(r["score"] * 100)] + r["reasons"]
                          for r in d["related"]]
        shards[shard_of(d["slug"])][d["slug"]] = det
    shard_bytes = 0
    for n in range(SHARDS):
        text = compact(shards.get(f"{n:02x}", {}))
        shard_bytes += len(text.encode("utf-8"))
        write_text(os.path.join(folder, "details", f"{n:02x}.json"), text)
    home = {k: index[k] for k in ("builtAt", "counts", "airplayFrom", "regions", "stubs")}
    # Style suggestions: terms used by at least two artists (a term only one artist uses
    # still works as a filter; it just isn't suggested). [term, artists].
    home["styles"] = [[s["term"], s["artists"]] for s in index["styles"] if s["artists"] >= 2]
    home["version"] = version
    home["names"] = [[d["slug"], d["name"], d["region"]] for d in docs]
    # Artists per state, including those with no region (the explore state filter's count).
    home["states"] = dict(sorted(collections.Counter(d["state"] for d in docs if d["state"]).items()))
    # The home page's fresh list: the freshest artists nationally, as core rows, so it
    # shows before core.json loads. Ties keep build order, as the explore sort does.
    now = datetime.fromisoformat(index["builtAt"])
    home["fresh"] = {"fields": CORE_FIELDS,
                     "rows": [core_row(d) for d in sorted(docs, key=lambda d: -freshness(d, now))[:HOME_FRESH]]}
    home_text = compact(home)
    write_text(os.path.join(OUT, "home.json"), home_text)
    # Older builds: keep the newest few folders, drop the rest and the old single-file output.
    folders = sorted(f for f in os.listdir(OUT) if re.fullmatch(r"\d{8}T\d{6}", f))
    for old in folders[:-KEEP_VERSIONS]:
        shutil.rmtree(os.path.join(OUT, old))
    for old in ("explore.js", "index.json"):
        if os.path.exists(os.path.join(OUT, old)):
            os.remove(os.path.join(OUT, old))
    kb = lambda n: f"{n / 1024:,.0f} KB"
    print(f"wrote {OUT}/home.json ({kb(len(home_text.encode()))}), {version}/core.json "
          f"({kb(len(core_text.encode()))}) and {SHARDS} detail files ({kb(shard_bytes)} in all, "
          f"about {kb(shard_bytes / SHARDS)} each)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--show", metavar="SLUG", help="print one artist's document")
    args = ap.parse_args()
    index = build()
    if not index["artists"] and not args.show:
        sys.exit(f"No artists in {RAW}: not writing a build (the last one in {OUT} is kept).")
    if args.show:
        doc = next((d for d in index["artists"] if d["slug"] == args.show), None)
        if doc:
            names = {d["slug"]: d["name"] for d in index["artists"]} | index["stubs"]
            for r in doc["related"]:
                r["reasons"] = [reason_text(x[0], x[1] if len(x) > 1 else None, doc["name"],
                                            names.get(r["slug"], r["slug"])) for x in r["reasons"]]
        print(json.dumps(doc, indent=2, ensure_ascii=False) if doc else f"{args.show}: not saved")
        return
    os.makedirs(OUT, exist_ok=True)
    c = index["counts"]
    with_rel = sum(1 for d in index["artists"] if d["related"])
    print(f"{c['artists']} artists ({with_rel} with related artists), {c['stubs']} linked-only artists, "
          f"{c['episodes']} episodes, {len(index['styles'])} style terms")
    write_site(index)


if __name__ == "__main__":
    main()
