"""Link-preview images: one 1200x630 PNG per artist page, and one per place or style
(groups.py), drawn by a headless Edge or Chrome from site/cards/card.html (project-history.md,
Design: share cards).

deploy.py calls draw(). Images are kept in data/cards/ between deploys, each named
<name>.<hash>.png (an artist's slug, or <kind>_<slug> for a group: "_" is never in a
slug), the hash covering what the card shows and the files that draw it, so only new or
changed cards are drawn again (all of them after a design change: about 30 minutes for
8,000), and the name changes whenever the image does (the host caches them for a year).
Images nothing uses any more are deleted.
"""
import base64
import hashlib
import json
import os
import threading
import time
from pathlib import Path

import common
from common import Abort

CACHE = common.ROOT / "data" / "cards"
SITE = common.ROOT / "site"
# What draws a card: a change to any of these redraws every card.
DESIGN = ["cards", "js/html.js", "js/marks.js", "style.css", "fonts"]
WIDTH, HEIGHT = 1200, 630
# At most this many of each on a card; chips that don't fit drop off whole.
TAGS, INFERRED, SOUNDS = 8, 8, 3


def design_hash(site=SITE):
    h = hashlib.sha256()
    for rel in DESIGN:
        path = site / rel
        for f in sorted(path.rglob("*") if path.is_dir() else [path], key=str):
            if f.is_file():
                h.update(f.relative_to(site).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def card_inputs(artist, detail):
    """What an artist's card shows: the page draws exactly this (drawCard in
    site/cards/card.js), and the image's name is a hash of it."""
    genres = artist.get("genres") or []
    own = {g.lower() for g in genres}
    return {"slug": artist["slug"], "name": artist["name"], "region": artist.get("region"),
            "state": artist.get("state"), "genres": genres,
            "tags": [t for t in artist.get("tags") or [] if t not in own][:TAGS],
            "inferred": [i[0] for i in (artist.get("inferred") or [])[:INFERRED]],
            "soundsLike": (detail.get("soundsLike") or [])[:SOUNDS]}


def card_name(inputs, design, name=None):
    """<name>.<hash>.png; name defaults to the artist's slug."""
    key = hashlib.sha256((design + json.dumps(inputs, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
    return f"{name or inputs['slug']}.{key[:10]}.png"


def plan(build, version, slugs_ok, site=SITE):
    """{slug: (image file name, card_inputs)} for every artist slugs_ok accepts."""
    folder = Path(build) / version
    core = json.loads((folder / "core.json").read_text(encoding="utf-8"))
    details = {}
    for path in (folder / "details").glob("*.json"):
        details.update(json.loads(path.read_text(encoding="utf-8")))
    design = design_hash(site)
    out = {}
    for row in core["rows"]:
        a = dict(zip(core["fields"], row, strict=True))
        if slugs_ok(a["slug"]):
            inputs = card_inputs(a, details.get(a["slug"]) or {})
            out[a["slug"]] = (card_name(inputs, design), inputs)
    return out


def save(path, data):
    """Write atomically: a half-written image would count as drawn on the next run."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def draw(build, version, slugs_ok, cache=CACHE, site=SITE, log=print, workers=None, groups=None):
    """Make sure cache/ holds every artist's card, and every group's (groups: {name:
    card inputs}), drawing those missing; delete the rest. Returns {slug or group name:
    file name in cache/}. A run that stops keeps what it drew."""
    planned = plan(build, version, slugs_ok, site)
    if groups:
        design = design_hash(site)
        planned.update({name: (card_name(inputs, design, name), inputs) for name, inputs in groups.items()})
    names = {slug: name for slug, (name, _) in planned.items()}
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    missing = sorted((name, inputs) for name, inputs in planned.values() if not (cache / name).is_file())
    if missing:
        log(f"drawing {len(missing)} share cards ({len(names) - len(missing)} unchanged)")
        draw_missing(Path(build).parent, missing, cache, log, workers or WORKERS)
    keep = set(names.values())
    for old in cache.glob("*.png"):
        if old.name not in keep:
            old.unlink()
    return names


# Browsers drawing at once. Each screenshot waits about a second for the browser (Edge on
# Windows, however simple the page), so several side by side are much faster; 12 at once
# didn't all start.
WORKERS = 6


def draw_missing(data_dir, missing, cache, log, workers):
    from headless import site_server  # only when there is drawing to do
    done, errors, lock = [0], [], threading.Lock()
    # The browsers load the page one at a time (the local server can stall when several
    # load at once), then all draw at once. Drawing needs no requests: the data is passed in.
    loading = threading.Lock()
    started = time.monotonic()

    def progress():
        with lock:
            done[0] += 1
            if done[0] % 250 == 0 or done[0] == len(missing):
                log(f"  {done[0]} of {len(missing)} ({time.monotonic() - started:.0f}s)")

    with site_server(data_dir) as base:
        threads = [threading.Thread(target=draw_some,
                                    args=(base, missing[i::workers], cache, progress, errors, loading))
                   for i in range(min(workers, len(missing)))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    if errors:
        raise Abort(f"Drawing share cards failed ({len(errors)} of {len(threads)} browsers): {errors[0]}. "
                    f"The cards drawn are kept: run again to draw the rest.")


def open_card_page(dt, base, tries=3):
    error = ""
    for _ in range(tries):
        dt.call("Page.navigate", url=f"{base}/cards/card.html")
        if wait_for_card_page(dt) == "1":
            return
        error = dt.js("document.body.dataset.error") or "no answer in 2 minutes"
    raise Abort(f"the card page (site/cards/card.html) didn't load after {tries} tries: {error}")


def wait_for_card_page(dt):
    from headless import wait_for
    wait_for(dt, "document.body.dataset.ready === '1' || document.body.dataset.error", timeout=120)
    return dt.js("document.body.dataset.ready")


def draw_some(base, todo, cache, progress, errors, loading):
    """One browser drawing its share of the cards (a thread of draw_missing)."""
    from headless import browser
    try:
        with browser() as dt:
            dt.call("Emulation.setDeviceMetricsOverride", width=WIDTH, height=HEIGHT, deviceScaleFactor=1, mobile=False)
            dt.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
            with loading:
                open_card_page(dt, base)
            for name, inputs in todo:
                dt.js(f"drawCard({json.dumps(inputs)})", await_promise=True)
                shot = dt.call("Page.captureScreenshot", format="png",
                               clip={"x": 0, "y": 0, "width": WIDTH, "height": HEIGHT, "scale": 1})
                save(cache / name, base64.b64decode(shot["data"]))
                dt.events.clear()  # events pile up otherwise
                progress()
    except Exception as e:  # reported by draw_missing, after the other browsers finish
        errors.append(f"{type(e).__name__}: {e}")


def main():
    """py cards.py <slug> | place:<place> | style:<style> ...: draw those cards from the
    latest build into data/cards/preview/, to look at (place:Brisbane, place:VIC,
    "style:hip hop")."""
    import sys

    import groups
    wanted = sys.argv[1:]
    if not wanted:
        sys.exit(main.__doc__)
    build = common.ROOT / "data" / "build"
    try:
        version = json.loads((build / "home.json").read_text(encoding="utf-8"))["version"]
        planned = {s: inputs for s, (_, inputs) in plan(build, version, lambda s: s in wanted).items()}
        if any(":" in w for w in wanted):
            now, found = groups.from_build(build, version)
            planned |= {f"{g['kind']}:{g['value']}": groups.card_inputs(g, now) for g in found}
        if unknown := [w for w in wanted if w not in planned]:
            raise Abort(f"No card for: {', '.join(unknown)} (styles need {groups.STYLE_MIN}+ artists)")
        out = CACHE / "preview"
        out.mkdir(parents=True, exist_ok=True)
        files = [(w.replace(":", "_").replace(" ", "-") + ".png", planned[w]) for w in wanted]
        draw_missing(build.parent, files, out, print, min(WORKERS, len(files)))
        print(f"wrote {len(files)} cards to {out}")
    except Abort as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
