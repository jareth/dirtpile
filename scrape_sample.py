#!/usr/bin/env python3
"""
Phase 1 sample scraper for triple j Unearthed.

Fetches the Unearthed homepage once, takes the newest tracks from the
"discover" list (the homepage embeds 75; the UI shows 20 per "load more"),
and saves the full raw artist record for each unique artist.

Standard library only. Run:
    py scrape_sample.py              # all homepage tracks, 15s between requests
    py scrape_sample.py --pages 3    # only the first 60 tracks

Output:
    data/raw/homepage/<timestamp>.json      homepage track list snapshot
    data/raw/artists/<slug>.json            one file per artist (raw record)
"""
import argparse
import datetime as dt
import sys
from pathlib import Path

from fetch import BASE, Fetcher, FetchError, RobotsDisallowed, now_iso, user_agent, write_json
from page_data import PageFormatError, clean_page_props, extract_artist, find_props, is_slug

HOME_URL = f"{BASE}/triplejunearthed"
ARTIST_URL = f"{BASE}/triplejunearthed/artist/{{slug}}"
TRACKS_PER_PAGE = 20


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pages", type=int, default=None,
                    help="UI pages of 20 tracks to sample (default: all tracks on the homepage)")
    ap.add_argument("--delay", type=float, default=15.0, help="minimum seconds between requests (default 15)")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "data" / "raw"),
                    help="output folder (default data/raw)")
    ap.add_argument("--contact", default="", help="contact URL or email to include in the User-Agent")
    ap.add_argument("--force", action="store_true", help="re-fetch artists that already have a file")
    args = ap.parse_args()

    out = Path(args.out)
    fetcher = Fetcher(args.delay, user_agent("sample", args.contact))

    # 1. Homepage
    print(f"Fetching homepage {HOME_URL}", flush=True)
    try:
        html = fetcher.get(HOME_URL)
        if html is None:
            sys.exit("Homepage not found (404).")
        showcase, home_meta = find_props(html, "discoverTracks")
    except (RobotsDisallowed, FetchError, PageFormatError) as e:
        sys.exit(f"Homepage: {e}")
    discover = showcase.get("discoverTracks") or []
    if not discover:
        sys.exit("No discoverTracks on the homepage; structure may have changed.")

    tracks = discover if args.pages is None else discover[:args.pages * TRACKS_PER_PAGE]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    write_json(out / "homepage" / f"{stamp}.json", {
        "crawledAt": now_iso(),
        "url": HOME_URL,
        **home_meta,
        "discoverTracksAvailable": len(discover),
        "sampledTracks": tracks,
        "popularTracks": showcase.get("popularTracks"),
        "trackOfTheDay": showcase.get("trackOfTheDay"),
    })

    slugs = []
    for t in tracks:
        slug = (t.get("artist") or {}).get("slug")
        if is_slug(slug) and slug not in slugs:
            slugs.append(slug)
    print(f"{len(tracks)} tracks -> {len(slugs)} unique artists "
          f"(~{len(slugs) * (args.delay + 1.5) / 60:.0f} min at this delay)", flush=True)

    # 2. Artists
    ok = skipped = missing = failed = 0
    for i, slug in enumerate(slugs, 1):
        path = out / "artists" / f"{slug}.json"
        if path.exists() and not args.force:
            skipped += 1
            print(f"[{i}/{len(slugs)}] {slug}: already saved, skipping", flush=True)
            continue
        url = ARTIST_URL.format(slug=slug)
        try:
            html = fetcher.get(url)
            if html is None:
                missing += 1
                print(f"[{i}/{len(slugs)}] {slug}: 404", flush=True)
                continue
            props, meta = extract_artist(html, slug)
            write_json(path, {
                "crawledAt": now_iso(),
                "url": url,
                **meta,
                "pageProps": clean_page_props(props),
            })
            ok += 1
            profile = props["profile"]
            print(f"[{i}/{len(slugs)}] {slug}: saved "
                  f"({len(profile.get('tracks') or [])} tracks)", flush=True)
        except RobotsDisallowed as e:
            sys.exit(str(e))
        except (FetchError, PageFormatError) as e:  # anything else is a bug: traceback
            if getattr(e, "stop_run", False):
                sys.exit(f"Stopped: {e}")
            failed += 1
            print(f"[{i}/{len(slugs)}] {slug}: FAILED {e!r}", flush=True)
            if failed >= 5:
                sys.exit("5 failures; stopping so we don't hammer the site.")

    print(f"\nDone. saved={ok} skipped={skipped} 404={missing} failed={failed}")
    print(f"Next: py report.py --raw {out}")


if __name__ == "__main__":
    main()
