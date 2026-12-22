"""Places and styles: the explore links that get their own link preview, like the artist
pages do (project-history.md, Hosting: link previews).

A group is one explore list: a state (/explore?place=VIC), a region (place=Brisbane) or
a style with STYLE_MIN artists or more (style=shoegaze). Each gets a share card (layout H
in site/cards/card.js: its name, how many artists, the four freshest) and a copy of the
page at pages/<kind>/<slug>.html, which .htaccess serves for its explore URL. Explore
URLs with anything else in them (two styles, a place and a style, a sort) keep the site's
own preview.

The lists follow the explore page's rules (explore.js): every artist in the place, or
every artist matching the style (own genres and tags, partial words, styles inferred from
Sounds Like), freshest first, matches weighted double. tests/test_groups.py checks them
against tests/site_logic.py, which the render tests check against the page itself.
"""
import json
import math
import re
import urllib.parse
import zlib
from datetime import datetime, timezone
from pathlib import Path

from build import freshness

STYLE_MIN = 10  # a style needs this many artists (home.json's counts) for its own preview
SHOWN = 4  # artists on a card
STATE_NAMES = {"ACT": "Australian Capital Territory", "NSW": "New South Wales", "NT": "Northern Territory",
               "QLD": "Queensland", "SA": "South Australia", "TAS": "Tasmania", "VIC": "Victoria",
               "WA": "Western Australia"}  # model.js STATE_NAMES
STYLE_COLOURS = 5  # card.css .sc-0 to .sc-4: a style's banner colour, picked by its name

# Explore URLs .htaccess maps to a page on its own: a value of one to four words of
# letters and digits, the words joined by "+" or "%20" (the site makes both). The page is
# pages/<kind>/<the words joined by "-">. Other values (r&b, 80's) get a rule of their own
# (special_rules), written into dist/.htaccess by deploy.py.
WORDS_RE = re.compile(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+){0,3}")
# Characters encodeURIComponent leaves as they are (URLSearchParams escapes them).
URI_SAFE = set("-_.!~*'()")


def days_ago(date, now):
    if not date:
        return math.inf
    return (now - datetime.fromisoformat(date).replace(tzinfo=timezone.utc)).total_seconds() / 86400


def is_fresh(a, now):
    """The site's fresh badge (model.js isFresh): an upload in 45 days, or a run of reviews."""
    return days_ago(a["latestUpload"], now) < 45 or (a["reviewBuzz"] or 0) >= 4


def style_weight(a, term):
    """How well an artist matches one style, as model.js styleMatch: 1 for an own genre or
    tag, 0.8 for a word of 4+ letters inside one, 0.5 x weight + 0.2 for an inferred
    style, None for no match."""
    own = set(a["tags"]) | {g.lower() for g in a["genres"]}
    if term in own:
        return 1
    if len(term) >= 4 and any(term in o for o in own):
        return 0.8
    for t, w, _ in a["inferred"]:
        if t == term or (len(term) >= 4 and term in t):
            return 0.5 * w + 0.2
    return None


def slug(value):
    """(page name, whether .htaccess's word rules find it). None for a value with no
    letters or digits."""
    if WORDS_RE.fullmatch(value):
        return value.replace(" ", "-"), True
    words = re.findall(r"[A-Za-z0-9]+", value.replace("&", " and ").replace("+", " plus "))
    return ("-".join(words), False) if words else None


def query_pattern(kind, value):
    """A regex for the query string of /explore?<kind>=<value>, however it's escaped:
    spaces as "+" or "%20", hex in either case, encodeURIComponent's unescaped few."""
    out = []
    for ch in value:
        if ch.isascii() and ch.isalnum():
            out.append(ch)
        elif ch == " ":
            out.append(r"(?:%20|\+)")
        else:
            esc = "".join("%" + "".join(f"[{c}{c.lower()}]" if c.isalpha() else c for c in f"{b:02X}")
                          for b in ch.encode("utf-8"))
            out.append(f"(?:{esc}|{re.escape(ch)})" if ch in URI_SAFE else esc)
    return f"^{kind}=" + "".join(out) + "$"


def explore_url(kind, value, site_url):
    return f"{site_url}/explore?{kind}={urllib.parse.quote(value, safe='')}"


def groups(home, artists, now):
    """Every group, in a stable order: [{kind, value, slug, words, title, artists (the
    explore list, in order), ...}]. artists: core rows as dicts."""
    regions = {}
    for r in home["regions"]:
        regions.setdefault(r["region"], r["state"])  # in two states: the first listed, as explore.js
    genre_names = {g.lower(): g for a in artists for g in a["genres"]}
    found = []
    for st in sorted(home["states"]):
        found.append({"kind": "place", "value": st, "title": STATE_NAMES.get(st, st), "kicker": "State",
                      "state": st, "match": lambda a, st=st: 0 if a["state"] == st else None})
    for region in sorted(regions):
        found.append({"kind": "place", "value": region, "title": region, "kicker": f"Region · {regions[region]}",
                      "state": regions[region], "match": lambda a, r=region: 0 if a["region"] == r else None})
    for term, n in home["styles"]:
        if n >= STYLE_MIN:
            genre = genre_names.get(term)
            found.append({"kind": "style", "value": term, "title": genre or term[:1].upper() + term[1:],
                          "kicker": "Genre" if genre else "Style", "state": "",
                          "match": lambda a, t=term: style_weight(a, t)})
    out, taken = [], set()
    for g in found:
        name = slug(g["value"])
        if not name or (g["kind"], name[0]) in taken:  # two values, one page name: the first wins
            continue
        taken.add((g["kind"], name[0]))
        match = g.pop("match")
        rows = [(a, w) for a in artists if (w := match(a)) is not None]
        rows.sort(key=lambda r: r[1] * 2 + freshness(r[0], now), reverse=True)
        out.append({**g, "slug": name[0], "words": name[1], "artists": [a for a, _ in rows]})
    return out


def from_build(build, version):
    """(now, every group) from a build folder (data/build, as build.py writes it)."""
    build = Path(build)
    home = json.loads((build / "home.json").read_text(encoding="utf-8"))
    core = json.loads((build / version / "core.json").read_text(encoding="utf-8"))
    artists = [dict(zip(core["fields"], row, strict=True)) for row in core["rows"]]
    now = datetime.fromisoformat(home["builtAt"])
    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return now, groups(home, artists, now)


def name(g):
    """A group's card and page name: <kind>_<slug>."""
    return f"{g['kind']}_{g['slug']}"


def card_inputs(g, now):
    """What a group's card shows (drawCard in site/cards/card.js draws exactly this)."""
    shown = g["artists"][:SHOWN]
    n = len(g["artists"])
    if g["kind"] == "place":
        headline = f"{n:,} local artist{'' if n == 1 else 's'}"
        about = lambda a: ", ".join(a["genres"])  # noqa: E731
    else:
        headline = f"{n:,} artist{'' if n == 1 else 's'}"
        about = lambda a: ", ".join(x for x in (a["region"], a["state"]) if x)  # noqa: E731
    own = lambda a: [t for t in a["tags"] if t not in {x.lower() for x in a["genres"]}]  # noqa: E731
    return {"kind": "group", "title": g["title"], "kicker": g["kicker"], "headline": headline,
            "state": g["state"],
            "colour": None if g["state"] else zlib.crc32(g["value"].encode()) % STYLE_COLOURS,
            "label": "Fresh right now" if shown and all(is_fresh(a, now) for a in shown) else "Latest",
            "artists": [{"slug": a["slug"], "name": a["name"], "genres": a["genres"], "tags": own(a),
                         "about": about(a)} for a in shown]}


def describe(g, now):
    """A group's link-preview description."""
    n = len(g["artists"])
    if g["kind"] == "place":
        where = STATE_NAMES.get(g["value"]) or f"{g['value']}, {g['state']}"
        lead = f"{n:,} artist{'' if n == 1 else 's'} from {where} on triple j Unearthed."
    else:
        lead = f"{n:,} {g['value']} artist{'' if n == 1 else 's'} on triple j Unearthed."
    names = [a["name"] for a in g["artists"][:3]]
    parts = [lead]
    if names:
        label = card_inputs(g, now)["label"]
        listed = ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]
        parts.append(f"{label}: {listed}.")
    parts.append("Find new local music on Dirtpile.")
    return " ".join(parts)


def page_title(g):
    """The explore page's own title for it (explore.js setTitle)."""
    return f"{STATE_NAMES.get(g['value'], g['value']) if g['kind'] == 'place' else g['value']} · Dirtpile"


def special_rules(found):
    """.htaccess lines for the groups the word rules don't find (deploy.py writes them in
    at "# Group pages with other characters")."""
    lines = []
    for g in found:
        if not g["words"]:
            lines += [f"  RewriteCond %{{QUERY_STRING}} {query_pattern(g['kind'], g['value'])}",
                      f"  RewriteRule ^explore$ pages/{g['kind']}/{g['slug']} [L]"]
    return lines
