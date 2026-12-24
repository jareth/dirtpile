"""The explore page's rules, written again in Python from project-history.md and the comments in
site/js (explore.js, model.js), so the render suite can check the page's results against
them (review: test gaps, site logic). They pinned down what the explore list shows, in
what order, before app.js was split into modules (K2), and still do.

expected(core, now, query) gives the slugs the page should list, in order.
"""
import datetime as dt
import json
import math
import urllib.parse
from pathlib import Path

PAGE_SIZE = 50  # explore.js PAGE_SIZE
STATES = {"ACT", "NSW", "NT", "QLD", "SA", "TAS", "VIC", "WA"}  # model.js STATE_NAMES


def artists(core):
    out = []
    for row in core["rows"]:
        a = dict(zip(core["fields"], row, strict=True))
        a["inferred"] = [{"term": t, "weight": w, "via": v} for t, w, v in a["inferred"]]
        out.append(a)
    return out


def parse(d):
    t = dt.datetime.fromisoformat(d)
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def days_ago(d, now):
    return (now - parse(d)).total_seconds() / 86400 if d else math.inf


def freshness(a, now):
    upload = 2 * math.exp(-days_ago(a["latestUpload"], now) / 60) if a["latestUpload"] else 0
    reviews = 2 * (1 - math.exp(-(a["reviewBuzz"] or 0) / 8))
    airplay = 0.05 * math.log1p(a["plays90"] or 0)
    return upload + reviews + airplay


def style_weights(a, terms, use_inferred):
    """Per term: 1 for an own tag or genre, 0.8 for a partial match (term of 4+ letters
    inside an own term), 0.5 x weight + 0.2 for an inferred style, None for no match."""
    own = set(a["tags"]) | {g.lower() for g in a["genres"]}
    out = []
    for t in terms:
        if t in own:
            out.append(1)
        elif len(t) >= 4 and any(t in o for o in own):
            out.append(0.8)
        elif use_inferred and (inf := next((i for i in a["inferred"]
                                            if i["term"] == t or (len(t) >= 4 and t in i["term"])), None)):
            out.append(0.5 * inf["weight"] + 0.2)
        else:
            out.append(None)
    return out


def expected(core, now, query):
    """The slugs /explore?<query> lists, in order."""
    q = dict(urllib.parse.parse_qsl(query))
    place = q.get("place", "")
    state, region = (place, "") if place in STATES else ("", place)
    terms = [s.strip().lower() for s in q.get("style", "").split(",") if s.strip()]
    match_all = q.get("mode", "all") == "all"
    use_inferred = q.get("inferred") != "0"
    recent = q.get("recent", "")
    rows = []
    for a in artists(core):
        if state and a["state"] != state or region and a["region"] != region:
            continue
        if recent:
            last = max([d for d in (a["latestUpload"], a["lastReviewed"]) if d], default=None)
            if days_ago(last, now) > float(recent):
                continue
        match = 0
        if terms:
            found = [w for w in style_weights(a, terms, use_inferred) if w is not None]
            if (len(found) < len(terms)) if match_all else not found:
                continue
            match = sum(found) / len(terms)
        rows.append((a, match, freshness(a, now)))
    sort = q.get("sort", "fresh")
    keys = {
        "upload": lambda r: r[0]["latestUpload"] or "",
        "played": lambda r: r[0]["lastPlayed"] or "",
        "plays": lambda r: r[0]["plays"],
        "reviews": lambda r: r[0]["lastReviewed"] or "",
    }
    if sort in keys:  # newest or most first; ties keep build order, as Array.sort does
        rows.sort(key=keys[sort], reverse=True)
    else:
        rows.sort(key=lambda r: r[1] * 2 + r[2], reverse=True)
    return [r[0]["slug"] for r in rows]


def queries(core):
    """Explore URLs covering each rule, with terms taken from the data so each one
    finds something: an own tag, a partial word, a style only some artists infer."""
    arts = artists(core)
    own = {t for a in arts for t in a["tags"]}
    inferred_only = sorted({i["term"] for a in arts for i in a["inferred"]} - own) or \
        sorted({i["term"] for a in arts for i in a["inferred"]})
    common = sorted(own, key=lambda t: (-sum(t in a["tags"] for a in arts), t))
    tag, tag2 = common[0], common[1]
    partial = next((t[1:] for t in common if len(t) >= 5 and t[1:] not in own), None)
    state = max(STATES, key=lambda s: sum(a["state"] == s for a in arts))
    region = max({a["region"] for a in arts if a["region"]}, key=lambda r: sum(a["region"] == r for a in arts))
    qs = ["", f"place={state}", f"place={urllib.parse.quote(region)}",
          f"style={urllib.parse.quote(tag)}", f"style={urllib.parse.quote(tag)},{urllib.parse.quote(tag2)}",
          f"style={urllib.parse.quote(tag)},{urllib.parse.quote(tag2)}&mode=any",
          f"style={urllib.parse.quote(inferred_only[0])}",
          f"style={urllib.parse.quote(inferred_only[0])}&inferred=0",
          f"place={state}&style={urllib.parse.quote(tag)}&mode=any",
          # 30 days isn't in the page's menu, but URLs take any number, and the test
          # data has artists just either side of it.
          "recent=30", "recent=90", "recent=365", f"style={urllib.parse.quote(tag)}&recent=180"]
    if partial:
        qs.append(f"style={urllib.parse.quote(partial)}")
    for sort in ("upload", "played", "plays", "reviews"):
        qs += [f"sort={sort}", f"style={urllib.parse.quote(tag)}&mode=any&sort={sort}"]
    return qs


# JS run in the page: the slugs listed, and the count in the heading.
PAGE_RESULTS = """(() => ({
  slugs: [...document.querySelectorAll('.results .item a.name')]
    .map(a => decodeURIComponent(a.getAttribute('href').slice('/artist/'.length))),
  count: +((document.querySelector('#view .head p') || {}).textContent || '').replace(/[^0-9]/g, '').slice(0, 9) || 0,
}))()"""


def load_build(data_dir):
    with open(Path(data_dir) / "build" / "home.json", encoding="utf-8") as f:
        home = json.load(f)
    with open(Path(data_dir) / "build" / home["version"] / "core.json", encoding="utf-8") as f:
        core = json.load(f)
    return home, core
