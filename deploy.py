"""Publish the Dirtpile site: assemble dist/ from site/ and the latest build, then upload
it to the host over SSH.

    py deploy.py                       assemble dist/ and say what would be uploaded
    py deploy.py --upload              assemble dist/ and upload it
    py deploy.py --upload --host user@example.com --dir public_html/site

The host and folder can also come from DIRTPILE_SSH and DIRTPILE_DIR. Uploading uses the
ssh and scp that come with Windows (or any OpenSSH), with your SSH key: no password is
stored or asked for here (ssh itself asks if it needs one).

What dist/ holds:
  index.html           site/index.html less its comments, pointing at the hashed files
                       below, with the data version it goes out with and preloads for
                       that data and the two main fonts (data.js loads that version)
  js/<hash>/           site/js/, the modules: the folder is named by a hash of them all,
                       and their imports are relative, so they work unchanged
  style.<hash>.css     site/style.css, named by a hash of its contents
                       (names that change with the content let browsers cache for a year)
  fonts/               site/fonts/: each .woff2 named by a hash of its contents too
                       (style.css's /fonts/ URLs rewritten to match), licences as they are
  .htaccess, robots.txt  from hosting/
  share.png            site/share.png, the site's link-preview image (tools/share_card.py)
  artist/<slug>.html   index.html again for each artist, with that artist's title,
                       description, URL and preview image (.htaccess serves it for
                       /artist/<slug>; the page itself is the same)
  pages/<kind>/<slug>.html  the same for each state, region and style (groups.py), which
                       .htaccess serves for /explore?place=... or ?style=... alone
  cards/<name>.<hash>.png  the preview images, drawn by cards.py (a headless browser)
                       and kept in data/cards/ so only changed ones are redrawn
  data/build/<version>/   the latest build (py build.py), with home.json copied in (what
                       pages load) and a .json.gz beside each file (gzip -9; .htaccess
                       serves them)
  data/build/home.json  for pages cached from before the version was pinned

The upload is one compressed archive of what the host lacks: the data (only the .gz
copies, which the host unpacks the .json files from), the hashed files, new preview
images and all the page copies. The host unpacks it into deploy.part/, then puts it live
in an order that never shows a visitor a half-published site: the data folder, the
hashed files and images, home.json, then index.html and the page folders. Images no
page uses any more are deleted after the swap. Pages are cached for up to a day
(.htaccess), so before the swap the files the live page uses are marked as retired now
(retire_live). Afterwards the host keeps the newest two data folders, and drops older
data folders and hashed files (fonts included) retired more than a week ago.
"""
import argparse
import gzip
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import cards
import common
import groups
import uncomment
from common import Abort

ROOT = common.ROOT
SITE = ROOT / "site"
BUILD = ROOT / "data" / "build"
RAW = common.RAW
HOSTING = ROOT / "hosting"
CARD_CACHE = cards.CACHE
DIST = ROOT / "dist"
SITE_URL = "https://dirtpile.au"  # for the artist pages' og:url and canonical link
SLUG_RE = re.compile(r"[a-z0-9-]+")  # artist pages only for plain slugs (a few start with "-")
KEEP_VERSIONS = 2  # data folders always kept, newest first, however old
KEEP_DAYS = 7  # files a live page used stay this long after a deploy replaces them
PAGE_FOLDERS = ("artist", "pages")  # page copies for link previews, swapped in whole

# What the published data may contain (build.py, write_site). Anything else stops the
# deploy: reviewers' names and review text must never reach the public site. Kept apart
# from build.py's lists on purpose: a field added there isn't published until it's added
# here too, after a look at what it holds (a test checks the two agree).
CORE_FIELDS = {"slug", "name", "region", "state", "genres", "tags", "inferred", "latestUpload",
               "lastReviewed", "reviews", "reviews30", "reviewBuzz", "plays", "plays90", "lastPlayed"}
DETAIL_FIELDS = {"summary", "soundsLike", "links", "related"}
HOME_FIELDS = {"version", "builtAt", "counts", "airplayFrom", "regions", "stubs", "styles", "names",
               "fresh", "states"}


def hashed(name, data):
    p = Path(name)
    return f"{p.stem}.{hashlib.sha256(data).hexdigest()[:10]}{p.suffix}"


def hash_font_urls(text, names, source="style.css"):
    """Point /fonts/<name>.woff2 URLs (style.css's, index.html's preloads) at the hashed
    copies."""
    def swap(m):
        key = f"fonts/{m.group(1)}"
        if key not in names:
            raise Abort(f"site/{source} refers to /{key}, which site/fonts/ doesn't have")
        return f"/fonts/{names[key]}"
    return re.sub(r"/fonts/([\w.-]+\.woff2)", swap, text)


def check_data(version):
    """Stop if the build holds fields the site isn't meant to publish."""
    home = json.loads((BUILD / "home.json").read_text(encoding="utf-8"))
    problems = []
    if set(home) - HOME_FIELDS:
        problems.append(f"home.json: {sorted(set(home) - HOME_FIELDS)}")
    if set(home["fresh"]["fields"]) - CORE_FIELDS:
        problems.append(f"home.json fresh: {sorted(set(home['fresh']['fields']) - CORE_FIELDS)}")
    core = json.loads((BUILD / version / "core.json").read_text(encoding="utf-8"))
    if set(core["fields"]) - CORE_FIELDS:
        problems.append(f"core.json: {sorted(set(core['fields']) - CORE_FIELDS)}")
    if not core.get("rows") or not home.get("names"):
        raise Abort(f"Not deploying: the build in {BUILD} has no artists (review K5).")
    extra = set()
    for path in (BUILD / version / "details").iterdir():
        for d in json.loads(path.read_text(encoding="utf-8")).values():
            extra |= set(d) - DETAIL_FIELDS
    if extra:
        problems.append(f"details: {sorted(extra)}")
    if problems:
        raise Abort("Not deploying: the build has fields the site doesn't publish (update the lists "
                 "in deploy.py only if they are safe to make public):\n  " + "\n  ".join(problems))


# The content check (check_privacy). Review text is matched in 40-character windows
# taken every 20 characters, so any 60-character run of a review, or a whole review of
# 40+ characters, is caught; shorter reviews ("love it") are ordinary words and would
# match tags. Fans' display names aren't matched by value: on the real data hundreds
# equal an artist's name, a tag or a Sounds Like act. IDs identify them instead.
# Two things are left out of the text match, because on the real data they matched
# without being leaks: URLs (an Unearthed link alone is 47 characters), and an artist's
# own summary as build.py publishes it, which can share copy with a review (a quoted
# bio, promo text two acts share). Review text anywhere else stops the deploy.
TEXT_WINDOW, TEXT_STEP = 40, 20
SUMMARY_CHARS = 300  # build.py publishes the first 300 characters of the summary
URL_RE = re.compile(r"https?://\S+")


def _norm(text):
    return " ".join(URL_RE.sub(" ", text).split()).casefold()


def _own_summary(profile):
    """An artist's summary exactly as build.py publishes it (norm_space, then 300 chars)."""
    summary = profile.get("summary")
    return " ".join(summary.split())[:SUMMARY_CHARS] if isinstance(summary, str) else ""


def private_markers(raw):
    """What must never be published, from the raw files: fan reviewers' IDs and slugs,
    review IDs, review texts, and (to check stubs against) every slug seen as an artist."""
    from page_data import artist_slugs
    fan_ids, review_ids, windows, artists, summaries = set(), set(), set(), set(), set()

    def take_review(r):
        if r.get("id"):
            review_ids.add(str(r["id"]))
        rv = r.get("reviewer") or {}
        if rv and rv.get("userType") != "artist" and rv.get("id"):
            fan_ids.add(str(rv["id"]))
        body = _norm(r.get("body") or "") if isinstance(r.get("body"), str) else ""
        if len(body) >= TEXT_WINDOW:
            for i in range(0, len(body) - TEXT_WINDOW + 1, TEXT_STEP):
                windows.add(body[i:i + TEXT_WINDOW])

    def load(pattern):
        for path in Path(raw).glob(pattern):
            yield json.loads(path.read_text(encoding="utf-8"))

    n_artists = 0
    for rec in load("artists/*.json"):
        n_artists += 1
        pp = rec.get("pageProps") or {}
        artists.add((pp.get("profile") or {}).get("slug"))
        summaries.add(_own_summary(pp.get("profile") or {}))
        artists |= artist_slugs(rec)
        for key in ("reviewsOnArtist", "reviewsByUser"):
            for r in (pp.get(key) or {}).get("reviews") or []:
                take_review(r)
    for rec in load("homepage/*.json"):
        artists |= artist_slugs(rec)
        for r in (rec.get("reviewsShowcase") or {}).get("reviews") or []:
            take_review(r)
    for rec in load("history/*.json"):
        for f in rec.get("fetches") or []:
            review_ids.update(str(r["id"]) for key in ("droppedReviews", "droppedReviewsByUser")
                              for r in f.get(key) or [] if r.get("id"))
    for rec in load("episodes/*/*.json"):
        artists |= artist_slugs(rec)
    return {"artists_saved": n_artists, "ids": fan_ids | review_ids, "fan_ids": fan_ids,
            "windows": windows, "artists": artists - {None}, "summaries": summaries - {""}}


def published_strings(version):
    """Every string in the files the site publishes (keys too), as (file, string)."""
    folder = BUILD / version
    files = [BUILD / "home.json", folder / "core.json"] + sorted((folder / "details").glob("*.json"), key=str)
    for path in files:
        stack = [json.loads(path.read_text(encoding="utf-8"))]
        name = path.relative_to(BUILD).as_posix()
        while stack:
            o = stack.pop()
            if isinstance(o, dict):
                for k, v in o.items():
                    yield name, k
                    stack.append(v)
            elif isinstance(o, list):
                stack.extend(o)
            elif isinstance(o, str):
                yield name, o


def check_privacy(version, raw=None):
    """Stop if fans' IDs, review IDs or review text appear anywhere in the build, or a
    linked-only artist (stub) is a slug never seen as an artist (project-history.md, Reviews)."""
    m = private_markers(raw or RAW)
    if not m["artists_saved"]:
        raise Abort(f"Not deploying: no raw artist files in {raw or RAW} to check the build against.")
    found = {"fan or review IDs": [], "review text": []}
    for name, s in published_strings(version):
        if s in m["ids"]:
            found["fan or review IDs"].append(f"{name}: {s[:8]}...")
        if len(s) >= TEXT_WINDOW and m["windows"] and s not in m["summaries"]:
            t = _norm(s)
            if any(t[i:i + TEXT_WINDOW] in m["windows"] for i in range(len(t) - TEXT_WINDOW + 1)):
                found["review text"].append(f"{name}: {s[:30]!r}...")
    stubs = json.loads((BUILD / "home.json").read_text(encoding="utf-8")).get("stubs") or {}
    found["linked-only artists not seen as artists"] = [s for s in stubs if s not in m["artists"]]
    problems = [f"{label} ({len(v)}): " + "; ".join(v[:5]) for label, v in found.items() if v]
    if problems:
        raise Abort("Not deploying: the build holds data that must never be public:\n  " + "\n  ".join(problems))


# ---------------------------------------------------------------- artist pages for link previews
# Link previews (Discord, Slack, iMessage) read the HTML without running the site's
# script, so every page would show the site's own title. Each artist gets a copy of
# index.html with its own title, description, URL and preview image (cards.py: a card
# drawn from what the artist page shows; artwork is never rehosted). Only what the
# artist page shows goes in: no review text, and nothing dated, since previews are
# cached for weeks.

def describe(artist, sounds_like):
    """An artist's link-preview description: genres, place, tags, Sounds Like."""
    genres = " / ".join(artist.get("genres") or [])
    where = ", ".join(x for x in (artist.get("region"), artist.get("state")) if x)
    lead = f"{genres} artist" if genres else "Artist"
    parts = [f"{lead} from {where}." if where else f"{lead} on triple j Unearthed."]
    own = {g.lower() for g in artist.get("genres") or []}
    tags = [t for t in artist.get("tags") or [] if t not in own][:4]
    if tags:
        parts.append("Tagged " + ", ".join(tags) + ".")
    if sounds_like:
        acts = sounds_like[:3]
        listed = ", ".join(acts[:-1]) + " and " + acts[-1] if len(acts) > 1 else acts[0]
        parts.append(f"Sounds like {listed}.")
    parts.append("Find more new local music on Dirtpile.")
    return " ".join(parts)


# The tags share_page changes: each must be in index.html exactly once.
HEAD_TAGS = {
    "title": re.compile(r"<title>[^<]*</title>"),
    "description": re.compile(r'<meta name="description" content="[^"]*">'),
    "og:title": re.compile(r'<meta property="og:title" content="[^"]*">'),
    "og:description": re.compile(r'<meta property="og:description" content="[^"]*">'),
    "og:image": re.compile(r'<meta property="og:image" content="[^"]*">'),
    "og:image:alt": re.compile(r'<meta property="og:image:alt" content="[^"]*">'),
}


def share_page(page, title, description, url, image, image_alt):
    """index.html with its title and preview tags for one page, plus its URL."""
    t, d, u, i, ia = (html.escape(s, quote=True) for s in (title, description, url, image, image_alt))
    new = {"title": f"<title>{t}</title>",
           "og:image": f'<meta property="og:image" content="{i}">',
           "og:image:alt": f'<meta property="og:image:alt" content="{ia}">',
           "description": f'<meta name="description" content="{d}">',
           "og:title": f'<meta property="og:title" content="{t}">',
           "og:description": f'<meta property="og:description" content="{d}">\n'
                             f'<meta property="og:url" content="{u}">\n<link rel="canonical" href="{u}">'}
    for key, pattern in HEAD_TAGS.items():
        page, n = pattern.subn(lambda m, k=key: new[k], page)
        if n != 1:
            raise Abort(f"site/index.html should have one {key} tag (deploy.py, share_page)")
    return page


def write_artist_pages(page, version, card_names):
    """dist/artist/<slug>.html for every artist with a plain slug, each with its card
    (card_names: slug -> image in dist/cards/). Returns how many."""
    folder = BUILD / version
    core = json.loads((folder / "core.json").read_text(encoding="utf-8"))
    details = {}
    for path in (folder / "details").glob("*.json"):
        details.update(json.loads(path.read_text(encoding="utf-8")))
    out = DIST / "artist"
    out.mkdir()
    n = 0
    for row in core["rows"]:
        a = dict(zip(core["fields"], row, strict=True))
        if not (isinstance(a["slug"], str) and SLUG_RE.fullmatch(a["slug"])):
            continue
        sounds = (details.get(a["slug"]) or {}).get("soundsLike") or []
        text = share_page(page, f"{a['name']} · Dirtpile", describe(a, sounds), f"{SITE_URL}/artist/{a['slug']}",
                          f"{SITE_URL}/cards/{card_names[a['slug']]}", f"{a['name']} on Dirtpile")
        with open(out / f"{a['slug']}.html", "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        n += 1
    return n


def write_group_pages(page, found, now, card_names):
    """dist/pages/<kind>/<slug>.html for every group (groups.py), each with its card."""
    for g in found:
        name = groups.name(g)
        out = DIST / "pages" / g["kind"] / f"{g['slug']}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        title = groups.page_title(g)
        text = share_page(page, title, groups.describe(g, now), groups.explore_url(g["kind"], g["value"], SITE_URL),
                          f"{SITE_URL}/cards/{card_names[name]}", f"{title.removesuffix(' · Dirtpile')} on Dirtpile")
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return len(found)


SPECIAL_MARK = "  # Group pages with other characters (deploy.py)\n"


def write_htaccess(found):
    """hosting/.htaccess, with a rule for each group the word rules don't find."""
    text = (HOSTING / ".htaccess").read_text(encoding="utf-8")
    if text.count(SPECIAL_MARK) != 1:
        raise Abort(f"hosting/.htaccess should have the line {SPECIAL_MARK.strip()!r} once (deploy.py)")
    rules = "".join(line + "\n" for line in groups.special_rules(found))
    with open(DIST / ".htaccess", "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace(SPECIAL_MARK, SPECIAL_MARK + rules))


def assemble():
    """Build dist/ and return (version, hashed file names)."""
    version = json.loads((BUILD / "home.json").read_text(encoding="utf-8"))["version"]
    if not (BUILD / version).is_dir():
        raise Abort(f"data/build/{version} is missing: run py build.py")
    check_data(version)
    check_privacy(version)

    if DIST.is_dir():
        shutil.rmtree(DIST)
    (DIST / "data" / "build").mkdir(parents=True)
    page = strip("index.html", uncomment.html, (SITE / "index.html").read_text(encoding="utf-8"))
    names = {}
    # Fonts first: style.css refers to them, so its hash covers theirs.
    fonts = SITE / "fonts"
    if fonts.is_dir():
        (DIST / "fonts").mkdir()
        for font in sorted(fonts.iterdir(), key=str):
            data = font.read_bytes()
            out = font.name
            if font.suffix == ".woff2":
                out = names[f"fonts/{font.name}"] = hashed(font.name, data)
            (DIST / "fonts" / out).write_bytes(data)
    css = strip("style.css", uncomment.css, (SITE / "style.css").read_bytes().decode("utf-8"))
    css = hash_font_urls(css, names).encode("utf-8")
    names["style.css"] = hashed("style.css", css)
    (DIST / names["style.css"]).write_bytes(css)
    if page.count('"/style.css"') != 1:
        raise Abort('site/index.html should refer to "/style.css" exactly once')
    page = page.replace('"/style.css"', f'"/{names["style.css"]}"')
    page = hash_font_urls(page, names, "index.html")
    names["js"], page = copy_modules(page)
    page = pin_data(page, version)
    with open(DIST / "index.html", "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    now, found = groups.from_build(BUILD, version)
    names["cards"] = cards.draw(BUILD, version, SLUG_RE.fullmatch, cache=CARD_CACHE, site=SITE,
                                groups={groups.name(g): groups.card_inputs(g, now) for g in found})
    (DIST / "cards").mkdir()
    for card in names["cards"].values():
        shutil.copy2(Path(CARD_CACHE) / card, DIST / "cards" / card)
    names["artist pages"] = write_artist_pages(page, version, names["cards"])
    names["group pages"] = write_group_pages(page, found, now, names["cards"])
    if not (SITE / "share.png").is_file():
        raise Abort("site/share.png is missing: run py tools/share_card.py")
    shutil.copy2(SITE / "share.png", DIST)
    for path in HOSTING.iterdir():
        if path.name != ".htaccess":
            shutil.copy2(path, DIST)
    write_htaccess(found)
    shutil.copy2(BUILD / "home.json", DIST / "data" / "build")
    shutil.copytree(BUILD / version, DIST / "data" / "build" / version)
    shutil.copy2(BUILD / "home.json", DIST / "data" / "build" / version)  # the copy pages load
    names["gzipped"] = precompress(DIST / "data" / "build" / version)

    all_files = [p for p in DIST.rglob("*") if p.is_file()]
    files, size = len(all_files), sum(p.stat().st_size for p in all_files)
    print(f"dist/: {files} files, {size / 1024 / 1024:.1f} MB (data version {version}; "
          f"{names['js']}/, {names['style.css']}, {names['artist pages']} artist pages, "
          f"{names['group pages']} place and style pages)")
    return version, names


def strip(name, how, text):
    """site/<name> less its comments (uncomment.py): they're notes on the project's own
    scripts and setup, for whoever works on it, not for the public site."""
    if name == "index.html" and re.search(r"<style|<script(?![^>]*\bsrc=)", text):
        raise Abort("site/index.html has an inline script or style: uncomment.html would need to skip it")
    try:
        return how(text)
    except ValueError as e:
        raise Abort(f"site/{name}: can't strip comments: {e}") from None


def pin_data(page, version):
    """index.html with the data version it goes out with, and preloads for that data
    (data.js reads the tag). A cached page then loads the data it was published with,
    from a folder that never changes, and both files start with the modules rather than
    after them. core.json at low priority: the page itself comes first."""
    folder = f"/data/build/{version}"
    tags = (f'<meta name="data-version" content="{version}">\n'
            f'<link rel="preload" href="{folder}/home.json" as="fetch" crossorigin>\n'
            f'<link rel="preload" href="{folder}/core.json" as="fetch" crossorigin fetchpriority="low">\n')
    if page.count("</head>") != 1 or 'name="data-version"' in page:
        raise Abort("site/index.html should have one </head> and no data-version tag of its own")
    return page.replace("</head>", tags + "</head>")


# Data files compressed here at the highest level, served by the host as they are
# (.htaccess); its own gzip is lighter (core.json: 836 KB, against 561 KB here).
GZIP_LEVEL = 9


def precompress(folder):
    """Write <file>.json.gz beside each JSON file under folder; returns how many."""
    count = 0
    for path in sorted(Path(folder).rglob("*.json"), key=str):
        # mtime=0: the same data gives the same bytes, so a rebuild can't look changed.
        with open(path.with_name(path.name + ".gz"), "wb") as out, \
                gzip.GzipFile(filename="", mode="wb", fileobj=out, compresslevel=GZIP_LEVEL, mtime=0) as z:
            z.write(path.read_bytes())
        count += 1
    return count


def copy_modules(page):
    """Copy site/js/ to dist/js/<hash>/, the hash covering every module, and point
    index.html's /js/ URLs there. Returns the folder (js/<hash>) and the page."""
    modules = {p.name: strip(f"js/{p.name}", uncomment.js, p.read_bytes().decode("utf-8")).encode("utf-8")
               for p in sorted((SITE / "js").iterdir(), key=str)}
    digest = hashlib.sha256(b"".join(n.encode() + b"\0" + d + b"\0" for n, d in modules.items())).hexdigest()[:10]
    if page.count('<script type="module" src="/js/main.js">') != 1:
        raise Abort('site/index.html should load "/js/main.js" as a module exactly once')
    if missing := sorted(set(re.findall(r'"/js/([^"]*)"', page)) - set(modules)):
        raise Abort(f"site/index.html refers to modules that aren't in site/js/: {', '.join(missing)}")
    (DIST / "js" / digest).mkdir(parents=True)
    for name, data in modules.items():
        (DIST / "js" / digest / name).write_bytes(data)
    return f"js/{digest}", page.replace('"/js/', f'"/js/{digest}/')


# What upload() puts into ssh arguments and remote shell commands (review S4). The
# remote shell sees these unquoted, so only plain names get through.
VERSION_RE = re.compile(r"\d{8}T\d{6}")  # a build folder, as build.py names them
JS_FOLDER_RE = re.compile(r"js/[0-9a-f]{10}")  # the modules' folder, as copy_modules names it
# A folder under the home folder: plain segments, no ".", "..", "~" or leading "/" or "-".
REMOTE_SEGMENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
# [user@]host or an ssh config alias; never starts with "-", which ssh would read as an option.
HOST_RE = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9._-]*@)?[A-Za-z0-9_][A-Za-z0-9.-]*")


def check_upload_inputs(host, remote, version, js_folder="js/0000000000"):
    """Stop before any ssh or scp call if an input could change what the remote
    commands do (they include rm -rf and find -delete)."""
    problems = []
    if not (isinstance(host, str) and HOST_RE.fullmatch(host)):
        problems.append(f"SSH destination {host!r}: expected user@host or an ssh alias")
    segments = remote.split("/") if isinstance(remote, str) else [""]
    if not all(REMOTE_SEGMENT_RE.fullmatch(seg) and seg not in (".", "..") for seg in segments):
        problems.append(f"remote folder {remote!r}: expected a folder under your home folder, "
                        "like public_html/site (no '..', '~', spaces or a leading '/')")
    if not (isinstance(version, str) and VERSION_RE.fullmatch(version)):
        problems.append(f"data version {version!r}: expected a build folder name like 20261220T101500")
    if not (isinstance(js_folder, str) and JS_FOLDER_RE.fullmatch(js_folder)):
        problems.append(f"modules folder {js_folder!r}: expected js/ and a 10-character hash")
    if problems:
        raise Abort("Not uploading:\n  " + "\n  ".join(problems))


def run(cmd, capture=False):
    print("  $ " + " ".join(cmd))
    r = subprocess.run(cmd, capture_output=capture, text=True)
    if r.returncode:
        raise Abort(f"failed ({r.returncode}){': ' + r.stderr.strip() if capture and r.stderr else ''}")
    return r.stdout if capture else ""


def cards_message(new, have, total):
    """How many share cards go up, always said, so a deploy that renames them all
    unexpectedly shows: "changed" ones replace a card the host has under another hash."""
    on_host = {n.rsplit(".", 2)[0] for n in have}
    changed = sum(n.rsplit(".", 2)[0] in on_host for n in new)
    size = sum((DIST / "cards" / n).stat().st_size for n in new) / 1024 / 1024
    return (f"share cards: uploading {len(new)} of {total} ({size:.1f} MB): {changed} changed, "
            f"{len(new) - changed} new; {total - len(new)} already on the host")


def upload(host, remote, version, names):
    """Publish dist/ in three connections (each may ask for a passphrase): ask what the
    host has, send one compressed archive of what it lacks, unpack it and swap it in."""
    ssh, scp = shutil.which("ssh"), shutil.which("scp")
    if not (ssh and scp):
        raise Abort("ssh and scp are needed (Windows: Settings > Optional features > OpenSSH Client)")
    check_upload_inputs(host, remote, version, names["js"])
    data = f"{remote}/data/build"
    answer = run([ssh, host, f"mkdir -p {data} {remote}/cards && "
                             f"(test -d {data}/{version} && echo have || echo need) && ls {remote}/cards"],
                 capture=True).split()
    if not {"have", "need"} & set(answer):
        raise Abort(f"The host didn't say whether it has data/build/{version}: {' '.join(answer)[:200]!r}")
    send_data = "need" in answer
    if not send_data:
        print(f"data/build/{version} is already on the host")
    have = set(answer)
    in_use = sorted(set(names["cards"].values()))
    new = [n for n in in_use if n not in have]
    print(cards_message(new, have, len(in_use)))
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "deploy.tgz"
        pack(archive, version, names, send_data, new, in_use)
        print(f"uploading {archive.stat().st_size / 1024 / 1024:.1f} MB, in one archive")
        # Not -q: scp shows its progress.
        run([scp, str(archive), f"{host}:{remote}/deploy.tgz.part"])
    run([ssh, host, " && ".join(publish_steps(remote, version, names, send_data))])
    print(f"published data version {version}")


def top_files(names):
    """Files that go in the site folder itself, besides index.html."""
    return (names["style.css"], ".htaccess", "robots.txt", "share.png")


def pack(archive, version, names, send_data, new_cards, in_use):
    """Write the upload: a .tar.gz laid out as publish_steps expects.

      data/        the data folder, only the .gz copies: the host makes the .json files
                   from them. If the host has the folder already, just its home.json.
      cards/       the preview images the host lacks; cards.txt lists every one in use
      js/, fonts/, artist/, pages/, index.html, top_files   as in dist/
      home.json    the one at the top of data/build/
    """
    folder = DIST / "data" / "build" / version
    files = sorted(folder.rglob("*.json.gz"), key=str) if send_data else [folder / "home.json.gz"]
    with tarfile.open(archive, "w:gz") as tar:
        for path in files:
            tar.add(path, arcname=f"data/{path.relative_to(folder).as_posix()}")
        for name in (*top_files(names), "index.html", "js", "fonts", *PAGE_FOLDERS):
            if name != "fonts" or (DIST / name).is_dir():
                tar.add(DIST / name, arcname=name)
        tar.add(DIST / "data" / "build" / "home.json", arcname="home.json")
        for n in new_cards:
            tar.add(DIST / "cards" / n, arcname=f"cards/{n}")
        listing = "".join(n + "\n" for n in in_use).encode("utf-8")
        info = tarfile.TarInfo("cards.txt")
        info.size = len(listing)
        tar.addfile(info, io.BytesIO(listing))


def publish_steps(remote, version, names, send_data):
    """The remote commands, in order, that unpack the archive and put it live. They run
    joined by &&, so a failure stops the rest: nothing live is touched until the whole
    archive has unpacked, and the page goes in only after everything it loads."""
    data, stage = f"{remote}/data/build", f"{remote}/deploy.part"
    steps = [
        # A folder left by an interrupted deploy goes first. tar -m: files date from now,
        # which the cleanup below goes by.
        f"rm -rf {stage} && mkdir {stage}",
        f"tar -xzmf {remote}/deploy.tgz.part -C {stage}",
        f"rm {remote}/deploy.tgz.part",
        # The .json beside each .json.gz (not gunzip -k: older hosts' gzip lacks it).
        f"cp -r {stage}/data {stage}/json && gzip -dr {stage}/json && cp -r {stage}/json/. {stage}/data/",
        # Archives from Windows carry no useful permissions: folders 755, files 644.
        f"chmod -R u=rwX,go=rX {stage}",
    ]
    if send_data:
        steps.append(f"mv {stage}/data {data}/{version}")
    else:
        # Uploaded by a deploy from before pages pinned the version: it may lack the
        # folder's own home.json, which the new page loads.
        steps.append(f"cp {stage}/data/home.json {stage}/data/home.json.gz {data}/{version}/")
    steps += [f"mv {stage}/{n} {remote}/{n}" for n in top_files(names)]
    # Copied over what's there: the names are hashes, so a file that exists is the same,
    # and it's dated now. cards/ is missing when the host has every image.
    steps += [f"(test ! -d {stage}/{d} || (mkdir -p {remote}/{d} && cp -r {stage}/{d}/. {remote}/{d}/ && "
              f"chmod -R u=rwX,go=rX {remote}/{d}))"
              for d in ("js", "fonts", "cards")]
    return steps + [
        retire_live(remote),
        # Also repairs folders from earlier deploys: every page file readable, nothing
        # writable by others.
        f"chmod -R u=rwX,go=rX {remote}/data",
        f"mv {stage}/home.json {data}/home.json",
        f"mv {stage}/index.html {remote}/index.html",
        # The old page folders out, the new ones in: between the two moves an artist or
        # explore URL gets index.html (the generic preview), never an error.
        *(f"rm -rf {remote}/{d}.old && (test ! -d {remote}/{d} || mv {remote}/{d} {remote}/{d}.old) && "
          f"mv {stage}/{d} {remote}/{d} && rm -rf {remote}/{d}.old" for d in PAGE_FOLDERS),
        # Preview images no page uses now ("--": some slugs start with "-").
        f"(cd {remote}/cards && ls | grep -vxF -f ../deploy.part/cards.txt | xargs -r rm -f --)",
        f"rm -rf {stage}",
        # Data folders: the newest two always stay (a page open during a deploy keeps
        # working); older ones once retire_live's mark is a week old.
        f"cd {data} && (ls -d [0-9]*T[0-9]* 2>/dev/null | sort | head -n -{KEEP_VERSIONS} | "
        f"xargs -r -I % find % -maxdepth 0 -mtime +{KEEP_DAYS} -exec rm -rf {{}} +)",
        # app.*.js: the single script before the modules (Dec 2026).
        f"cd ~ && find {remote} -maxdepth 2 -type f \\( -name 'app.*.js' -o -name 'style.*.css' "
        f"-o -path '{remote}/fonts/*.woff2' \\) -mtime +{KEEP_DAYS} -delete",
        # Module folders from earlier deploys; never this deploy's, however old it is.
        f"find {remote}/js -mindepth 1 -maxdepth 1 -type d ! -name {names['js'][3:]} -mtime +{KEEP_DAYS} "
        f"-exec rm -rf {{}} +",
    ]


# What a live page loads, as the page names it: modules, styles, data (since pinned).
LIVE_REFS = r"(js/[0-9a-f]{10}|style\.[0-9a-f]{10}\.css|data/build/[0-9]{8}T[0-9]{6})"


def retire_live(remote):
    """A remote command that marks the files the live page uses (index.html, and the
    fonts its styles name) as changed now, just before this deploy replaces it. The
    cleanup goes by that time, so pages browsers cached from it (up to a day) keep
    finding their files for KEEP_DAYS, however long ago those files were uploaded.
    touch -c: nothing that's missing is created."""
    fonts = r"fonts/[A-Za-z0-9._-]+\.woff2"
    return (f"(cd {remote} && if test -f index.html; then "
            f"refs=$(grep -oE '{LIVE_REFS}' index.html | sort -u); "
            f"fonts=$(for f in $refs; do case $f in *.css) grep -oE '{fonts}' $f;; esac; done); "
            f"echo $refs $fonts | xargs -r touch -c; fi)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upload", action="store_true", help="upload dist/ to the host")
    ap.add_argument("--host", default=os.environ.get("DIRTPILE_SSH"), help="SSH destination, user@host")
    ap.add_argument("--dir", default=os.environ.get("DIRTPILE_DIR"),
                    help="site folder on the host, from your home folder, like public_html/site")
    args = ap.parse_args()
    try:
        version, names = assemble()
        if not args.upload:
            print("Not uploaded. To publish: py deploy.py --upload --host user@host")
            return
        if not args.host:
            raise Abort("Give the SSH destination: --host user@host (or set DIRTPILE_SSH)")
        if not args.dir:
            raise Abort("Give the site folder on the host: --dir public_html/site (or set DIRTPILE_DIR)")
        upload(args.host, args.dir.rstrip("/"), version, names)
    except Abort as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
