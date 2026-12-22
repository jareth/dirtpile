"""A small, invented raw dataset shared by the unit tests and the render tests.

Every name here is made up: no real artists, reviewers or review text. The shapes follow
the raw files the crawler saves (see project-history.md, and data/raw/*): artist records with
pageProps, history files, homepage snapshots and episode pages.

    write_raw(root)     writes root/data/raw/... and returns the slugs written
    NOW                 the fixed build time the tests use

Some artists are hand-made so tests can check specific behaviour (review links, Sounds
Like naming another saved artist, a gone artist, place tags); the rest are generated
deterministically so the render tests have full lists to lay out.
"""
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def iso(days_ago, hours=0):
    return (NOW - timedelta(days=days_ago, hours=hours)).isoformat(timespec="seconds")


def track(tid, title, days_ago, genres=("indie",), played=()):
    return {"id": tid, "title": title, "uploadedOn": iso(days_ago), "playedOn": list(played),
            "genres": list(genres)}


def review(rid, days_ago, track_id, reviewer=None, body="Lovely.", artist=None):
    """A review on an artist's track. reviewer: (slug, name) for an artist reviewer, or
    None for a member of the public (named generically, as the tests never publish it)."""
    rv = ({"userType": "artist", "slug": reviewer[0], "profileName": reviewer[1], "id": "u-" + reviewer[0]}
          if reviewer else {"userType": "fan", "profileName": "Test Listener", "id": "u-fan-" + rid})
    t = {"id": track_id}
    if artist:
        t["artist"] = {"slug": artist[0], "profileName": artist[1]}
    return {"id": rid, "reviewedOn": iso(days_ago), "body": body, "rating": 4, "reviewer": rv, "track": t}


def artist(slug, name, region, state, genres, tags="", sounds_like="", summary="", tracks=(),
           reviews=(), reviews_total=None, by_user=(), crawled_days_ago=2, links=None, pick=None):
    profile = {"id": "id-" + slug, "slug": slug, "profileName": name, "region": region, "stateId": state,
               "genres": list(genres), "tags": tags, "soundsLike": sounds_like, "summary": summary,
               "userType": "artist", "lastModified": iso(30), "bio": "", "members": "",
               "tracks": list(tracks), "artistPick": [pick] if pick else []}
    for k, v in (links or {}).items():
        profile["socialLinks" + k] = v
    profile.setdefault("socialLinksSpotify", "")
    return {"crawledAt": iso(crawled_days_ago), "url": "https://www.abc.net.au/triplejunearthed/artist/" + slug,
            "format": "rsc", "deploymentId": "test",
            "pageProps": {"profile": profile,
                          "reviewsOnArtist": {"reviews": list(reviews),
                                              "pagination": {"total": reviews_total if reviews_total is not None
                                                             else len(reviews)}},
                          "reviewsByUser": {"reviews": list(by_user), "pagination": {"total": len(by_user)}}}}


def hand_made():
    """Artists with specific relationships the tests check."""
    return [
        artist("moss-arcade", "Moss Arcade", "Brisbane", "qld", ["indie", "rock"],
               tags="jangle pop, shoegaze, Brisbane, dream pop",
               sounds_like="For fans of: Velvet Kites, Paper Lanterns",
               summary="Four friends making fuzzy guitar songs in a Brisbane garage.",
               tracks=[track("t-ma-1", "Low Tide", 5, ["indie"], ["triplej"]),
                       track("t-ma-2", "Glass Hours", 90, ["rock"])],
               reviews=[review("r-ma-1", 3, "t-ma-1", ("tidal-hum", "Tidal Hum")),
                        review("r-ma-2", 10, "t-ma-1"), review("r-ma-3", 40, "t-ma-2")],
               reviews_total=12, links={"Spotify": "https://open.spotify.com/artist/test",
                                        "Instagram": "https://instagram.com/test"},
               pick={"id": "t-ma-1", "title": "Low Tide "}),
        artist("tidal-hum", "Tidal Hum", "Brisbane", "qld", ["indie"],
               tags="shoegaze, dream pop, reverb", sounds_like="Moss Arcade, Velvet Kites",
               summary="Bedroom shoegaze.", tracks=[track("t-th-1", "Undertow", 20)],
               by_user=[review("r-ma-1", 3, "t-ma-1", artist=("moss-arcade", "Moss Arcade"))]),
        artist("ember-lane", "Ember Lane", "Melbourne", "vic", ["electronic"],
               tags="house, #melbournemusic, garage, uk garage", sounds_like="Bass Theory and Night Owls",
               summary="Club tracks from Naarm.", tracks=[track("t-el-1", "Night Bus", 1, ["electronic"])],
               reviews=[review(f"r-el-{i}", i, "t-el-1") for i in range(1, 9)]),
        artist("gone-band", "Gone Band", "Perth", "wa", ["rock"], tags="garage rock",
               tracks=[track("t-gb-1", "Bye", 400)]),
        artist("salt-choir", "Salt Choir", "Hobart", "tas", ["folk"], tags="folk, harmonies, acoustic",
               sounds_like="Paper Lanterns", summary="Harmonies from the south.",
               tracks=[track("t-sc-1", "Kelp", 200, ["folk"])], crawled_days_ago=300),
        # A long name and long words, for the render tests' overflow checks.
        artist("the-extraordinarily-long-named-collective", "The Extraordinarily Long-Named Collective of "
               "Northern Rivers Bedroom Producers", "Northern Rivers", "nsw", ["electronic", "experimental"],
               tags="glitchcore, superlongunbrokentagwithoutspaces, ambient", sounds_like="Mono Bloom, Echo Parade",
               summary="Supercalifragilisticexpialidociouslylongwordwithnobreaks then normal words after it.",
               tracks=[track("t-lc-1", "An Unreasonably Long Track Title That Goes On And On", 8, ["electronic"])],
               reviews=[review("r-lc-1", 4, "t-lc-1")]),
    ]


FIRST = ["Velvet", "Static", "Copper", "Lilac", "Neon", "Paper", "Quiet", "Golden", "Hollow", "Silver",
         "Wild", "Rusty", "Lunar", "Coastal", "Midnight", "Hazy", "Bright", "Crimson"]
SECOND = ["Rivers", "Signals", "Harbour", "Machines", "Gardens", "Pilots", "Comets", "Ghosts", "Saints",
          "Tapes", "Wolves", "Mornings", "Orchids", "Engines"]
PLACES = [("Brisbane", "qld"), ("Melbourne", "vic"), ("Sydney", "nsw"), ("Perth", "wa"), ("Adelaide", "sa"),
          ("Hobart", "tas"), ("Darwin", "nt"), ("Canberra", "act"), ("Newcastle", "nsw"), ("Gold Coast", "qld")]
GENRES = [["indie"], ["pop"], ["rock"], ["electronic"], ["hip_hop"], ["folk"], ["r_b", "pop"], ["punk", "rock"],
          ["indie", "pop"], ["metal"], ["jazz"], ["dance", "electronic"]]
TAGS = ["dream pop", "shoegaze", "lo fi", "post punk", "synth pop", "bedroom pop", "alt country", "drill",
        "boom bap", "neo soul", "house", "techno", "garage", "surf rock", "emo", "math rock", "ambient",
        "hyperpop", "grunge", "jangle pop", "folk", "slowcore"]
REFS = ["Velvet Kites", "Paper Lanterns", "Night Owls", "Bass Theory", "Lucid Ferns", "The Copper Wires",
        "Echo Parade", "Sunday Static", "Harbour Lights", "Mono Bloom"]


def generated(n=60, seed=7):
    rnd = random.Random(seed)
    out, used = [], set()
    while len(out) < n:
        name = f"{rnd.choice(FIRST)} {rnd.choice(SECOND)}"
        slug = name.lower().replace(" ", "-")
        if slug in used:
            continue
        used.add(slug)
        region, state = rnd.choice(PLACES)
        genres = rnd.choice(GENRES)
        k = len(out)
        upload = rnd.choice([0, 2, 6, 15, 33, 70, 150, 420])
        tracks = [track(f"t-{slug}-{i}", f"Song {i} of {name}", upload + i * 40, genres,
                        ["triplej"] if rnd.random() < 0.2 else []) for i in range(rnd.randint(1, 3))]
        reviews = [review(f"r-{slug}-{i}", rnd.randint(0, 120), tracks[0]["id"]) for i in range(rnd.randint(0, 6))]
        out.append(artist(
            slug, name, region, state, genres,
            tags=", ".join(rnd.sample(TAGS, rnd.randint(1, 5))),
            sounds_like=", ".join(rnd.sample(REFS, rnd.randint(0, 3))),
            summary=f"{name} make {genres[0].replace('_', ' ')} songs in {region}." + (
                " They have been described, at length, as loud, careful and very hard to sum up in a"
                " single line, which makes this summary long enough to wrap." if k % 7 == 0 else ""),
            tracks=tracks, reviews=reviews, crawled_days_ago=rnd.randint(1, 100),
            links={"Bandcamp": f"https://{slug}.bandcamp.example"} if k % 3 == 0 else None))
    return out


def histories():
    """History files: one artist whose page has gone (404), one with dropped items."""
    return {
        "gone-band": {"slug": "gone-band", "fetches": [
            {"crawledAt": iso(60), "status": 200, "tracks": 1},
            {"crawledAt": iso(2), "status": 404}]},
        "tidal-hum": {"slug": "tidal-hum", "fetches": [
            {"crawledAt": iso(50), "status": 200, "tracks": 2},
            {"crawledAt": iso(2), "status": 200, "tracks": 1,
             "droppedTracks": [{"id": "t-th-0", "title": "First Light", "uploadedOn": iso(120),
                                "playedOn": [], "genres": ["indie"]}],
             "droppedReviews": [{"id": "r-th-old", "reviewedOn": iso(70), "trackId": "t-th-0",
                                 "reviewerType": "artist", "reviewer": "salt-choir"}]}]},
    }


def homepage():
    return {"crawledAt": iso(0, 6), "url": "https://www.abc.net.au/triplejunearthed",
            "tracksShowcase": {
                "discoverTracks": [dict(track("t-ma-3", "Brand New", 0), artist={"slug": "moss-arcade",
                                                                                 "profileName": "Moss Arcade"})],
                "popularTracks": [dict(track("t-sc-1", "Kelp", 200), artist={"slug": "salt-choir",
                                                                            "profileName": "Salt Choir"})],
                "trackOfTheDay": None},
            "reviewsShowcase": {"reviews": [
                review("r-home-1", 0, "t-el-1", ("unsaved-act", "Unsaved Act"),
                       artist=("ember-lane", "Ember Lane"))]}}


def episode():
    items = [{"id": "p1", "title": "Low Tide", "artist": "Moss Arcade",
              "unearthedUrl": "https://www.abc.net.au/triplejunearthed/artist/moss-arcade"},
             {"id": "p2", "title": "Night Bus", "artist": "Ember Lane",
              "unearthedUrl": "https://www.abc.net.au/triplejunearthed/artist/ember-lane"},
             {"id": "p3", "title": "Unknown Song", "artist": "Elsewhere",
              "unearthedUrl": "https://www.abc.net.au/triplejunearthed/artist/not-saved-yet"},
             {"id": "p4", "title": "Kelp (Live)", "artist": "Salt Choir", "unearthedUrl": ""}]
    return {"crawledAt": iso(1), "url": "https://www.abc.net.au/triplejunearthed/programs/tops/tops/123",
            "program": "tops", "episodeId": "123",
            "data": {"documentProps": {"tracklistPrepared": {"items": items, "from": iso(4)}}}}


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def write_raw(root, extra=True):
    """Write the dataset under root/data/raw. Returns the artist slugs written."""
    raw = Path(root) / "data" / "raw"
    arts = hand_made() + (generated() if extra else [])
    for a in arts:
        write_json(raw / "artists" / f"{a['pageProps']['profile']['slug']}.json", a)
    for slug, h in histories().items():
        write_json(raw / "history" / f"{slug}.json", h)
    write_json(raw / "homepage" / "20261201T060000Z.json", homepage())
    write_json(raw / "episodes" / "tops" / "123.json", episode())
    # The same episode saved twice (under another program folder) counts once.
    write_json(raw / "episodes" / "other" / "123.json", episode())
    return [a["pageProps"]["profile"]["slug"] for a in arts]


def data_root(root):
    """Point build.py at root/data/raw and root/data/build (a context manager)."""
    import contextlib
    from unittest import mock
    import build
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(build, "RAW", Path(root) / "data" / "raw"))
    stack.enter_context(mock.patch.object(build, "OUT", Path(root) / "data" / "build"))
    return stack


def build_site_data(root):
    """Write the raw dataset and run build.py on it, in root. Returns the index."""
    import contextlib
    import io
    import os
    import build
    write_raw(root)
    with data_root(root):
        index = build.build(now=NOW)
        os.makedirs(build.OUT, exist_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            build.write_site(index)
    return index
