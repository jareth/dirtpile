#!/usr/bin/env python3
"""
Summarise the raw artist sample so we can decide on the index shape.

    py report.py --raw data/raw            # prints and writes data/report.md
"""
import argparse
import json
from collections import Counter
from pathlib import Path


def filled(v):
    if v is None:
        return False
    if isinstance(v, (str, list, dict)):
        return len(v.strip() if isinstance(v, str) else v) > 0
    return True


def split_list(v):
    """Tags/soundsLike/members are comma-separated strings; tolerate lists too."""
    if not v:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [s.strip() for s in str(v).split(",") if s.strip()]


def pct(n, d):
    return f"{100 * n / d:.0f}%" if d else "-"


def top(counter, n=25):
    return ", ".join(f"{k} ({v})" for k, v in counter.most_common(n)) or "(none)"


def main(argv=None):
    ap = argparse.ArgumentParser()
    root = Path(__file__).resolve().parent  # the project folder, wherever it's run from
    ap.add_argument("--raw", default=str(root / "data" / "raw"))
    ap.add_argument("--out", default=str(root / "data" / "report.md"))
    args = ap.parse_args(argv)

    files = sorted((Path(args.raw) / "artists").glob("*.json"))
    if not files:
        raise SystemExit(f"No artist files in {args.raw}/artists")

    n = len(files)
    field_fill = Counter()
    field_types = {}
    regions, states, region_state = Counter(), Counter(), Counter()
    tags, tag_counts, sounds_like = Counter(), Counter(), Counter()
    artist_genres, track_genres, played_on = Counter(), Counter(), Counter()
    track_counts, unearthed_high, spam = Counter(), Counter(), Counter()
    reviews_on, reviews_by = [], []
    review_keys, reviewer_keys, reviewer_types = Counter(), Counter(), Counter()
    tag_examples, fav_examples, loving_examples = [], [], []
    social = Counter()

    for f in files:
        rec = json.loads(f.read_text(encoding="utf-8"))
        pp = rec.get("pageProps", {})
        p = pp.get("profile") or {}

        for k, v in p.items():
            field_types.setdefault(k, type(v).__name__)
            if filled(v):
                field_fill[k] += 1
            if k.startswith("socialLinks") and filled(v):
                social[k.replace("socialLinks", "")] += 1

        regions[p.get("region") or "(blank)"] += 1
        states[p.get("stateId") or "(blank)"] += 1
        region_state[f"{p.get('region') or '?'} / {p.get('stateId') or '?'}"] += 1

        t = split_list(p.get("tags"))
        tag_counts[len(t)] += 1
        tags.update(x.lower() for x in t)
        if t and len(tag_examples) < 15:
            tag_examples.append(f"{p.get('slug')}: {p.get('tags')}")
        sounds_like.update(x.lower() for x in split_list(p.get("soundsLike")))

        if filled(p.get("favouriteArtists")) and len(fav_examples) < 8:
            fav_examples.append(f"{p.get('slug')}: {json.dumps(p.get('favouriteArtists'), ensure_ascii=False)[:150]}")
        if filled(p.get("currentlyLoving")) and len(loving_examples) < 8:
            loving_examples.append(f"{p.get('slug')}: {json.dumps(p.get('currentlyLoving'), ensure_ascii=False)[:150]}")

        artist_genres.update(g if isinstance(g, str) else json.dumps(g) for g in (p.get("genres") or []))
        tr = p.get("tracks") or []
        track_counts[len(tr)] += 1
        for trk in tr:
            track_genres.update(trk.get("genres") or [])
            played_on.update(trk.get("playedOn") or [])

        unearthed_high[json.dumps(p.get("unearthedHigh"))[:60]] += 1
        spam[json.dumps(p.get("spamScore"))] += 1

        ro = pp.get("reviewsOnArtist") or {}
        rb = pp.get("reviewsByUser") or {}
        reviews_on.append((ro.get("pagination") or {}).get("total") or 0)
        reviews_by.append((rb.get("pagination") or {}).get("total") or 0)
        # The shape of reviews only: no text, names or IDs, since reviewers are mostly
        # members of the public (CLAUDE.md, Data handling).
        for r in ro.get("reviews") or []:
            review_keys.update(r.keys())
            rv = r.get("reviewer") if isinstance(r.get("reviewer"), dict) else {}
            reviewer_keys.update(rv.keys())
            reviewer_types[str(rv.get("userType"))] += 1

    L = []
    L.append(f"# Unearthed sample report\n\nArtists: **{n}**\n")

    L.append("## Profile field fill rates\n")
    L.append("| field | type | filled |\n|---|---|---|")
    for k in sorted(field_types, key=lambda k: -field_fill[k]):
        L.append(f"| {k} | {field_types[k]} | {field_fill[k]} ({pct(field_fill[k], n)}) |")

    L.append("\n## Location\n")
    L.append(f"- Distinct regions: {len(regions)}")
    L.append(f"- States: {top(states)}")
    L.append(f"- Regions: {top(regions, 60)}")
    L.append(f"- Region / state pairs: {top(region_state, 60)}")

    L.append("\n## Tags\n")
    L.append(f"- Tags per artist: {dict(sorted(tag_counts.items()))}")
    L.append(f"- Most common: {top(tags, 40)}")
    L.append("- Examples:")
    L += [f"  - {e}" for e in tag_examples]

    L.append("\n## Sounds Like\n")
    L.append(f"- Distinct names: {len(sounds_like)}; mentioned 2+ times: {sum(1 for v in sounds_like.values() if v > 1)}")
    L.append(f"- Most common: {top(sounds_like, 30)}")

    L.append("\n## Genres\n")
    L.append(f"- Artist genres: {top(artist_genres, 40)}")
    L.append(f"- Track genres: {top(track_genres, 40)}")

    L.append("\n## Tracks and airplay\n")
    L.append(f"- Tracks per artist: {dict(sorted(track_counts.items()))}")
    L.append(f"- Track plays by station: {top(played_on)}")

    L.append("\n## Reviews\n")
    over20 = sum(1 for x in reviews_on if x > 20)
    L.append(f"- Artists with any reviews: {sum(1 for x in reviews_on if x)} / {n}")
    L.append(f"- Max reviews on one artist: {max(reviews_on)}; artists over 20 (need paging): {over20}")
    L.append(f"- Artists who have written reviews: {sum(1 for x in reviews_by if x)} / {n}")
    L.append(f"- Review object keys: {top(review_keys)}")
    L.append(f"- Reviewer object keys: {top(reviewer_keys)}")
    L.append(f"- Reviewer types: {top(reviewer_types)}")

    L.append("\n## Other\n")
    L.append(f"- External links present: {top(social)}")
    L.append(f"- unearthedHigh values: {top(unearthed_high)}")
    L.append(f"- spamScore values: {top(spam)}")
    L.append("- favouriteArtists examples:")
    L += [f"  - {e}" for e in fav_examples] or ["  - (none)"]
    L.append("- currentlyLoving examples:")
    L += [f"  - {e}" for e in loving_examples] or ["  - (none)"]

    text = "\n".join(L) + "\n"
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    print(f"Written to {args.out}")


if __name__ == "__main__":
    main()
