# Unearthed Explorer

A way to explore the triple j Unearthed catalogue and find new music. The official site
(https://www.abc.net.au/triplejunearthed/music) only filters by a single genre and always
sorts newest first. This project re-indexes the public artist data as a network of related
artists, like last.fm's similar artists page but built only from Unearthed data. Search is
just a way to find a starting point.

It is a re-index of existing data, optimised for exploring. It links back to Unearthed for
audio, artwork and full reviews rather than hosting them.

## Approach: two phases

**Phase 1: local development (current)**
Collect raw data into local JSON files, work out what each field is worth, and define the
shape of the search index.

**Phase 2: online index**
Build a public search index from the local data and make it accessible on the web.

## Architecture

```
scraper  ->  raw JSON (source of truth)  ->  build step  ->  search index  ->  website
```

- **Raw JSON is the source of truth.** No relational database. One file per artist, saved
  exactly as the site provides it.
- **Unreadable raw files (decided 20 Dec, review C7):** every script reads saved JSON
  through `common.read_json`. The build, the report and recrawl planning report a bad
  file and carry on without it. The crawler never fetches over a record or history it
  can't read, since fetching would replace raw data that can't be rebuilt: it notes the
  artist as failing (see `status`) until the file is moved aside.
- **The search index is disposable.** It can be rebuilt from the raw files at any time, so
  changing fields, ranking or filters never needs a re-crawl. This also keeps the search
  engine choice open.
- **Derived fields are computed in the build step** (summaries, related artists, location
  facets), because they need the whole dataset.

## Data source

Artist pages embed a complete JSON record, so the scraper reads that instead of parsing
HTML.

**Format change (seen 17 Dec 2026):** the site moved from the Next.js `__NEXT_DATA__`
block to the App Router, which streams data as React Server Components payloads in
`self.__next_f.push(...)` scripts. The same artist fields, reviews and pagination are
still present (checked against a saved record). `page_data.py` reads both formats.
Differences in the new format: the profile gains `userType` and loses `currentlyLoving`
(always empty anyway); tracks gain `mood`, `language`, `lyrics`, `instrumental`,
`writer`, `producer`, `performers`, `year`, `tags`, `description` and a few admin fields.

Raw artist files keep the same wrapper in both formats (`crawledAt`, `url`, `pageProps`).
Old files have `buildId`; new ones have `"format": "rsc"` and `deploymentId` (the page's
`data-dpl-id`). The page data is saved as the site provides it, with RSC row references
resolved. Records saved in the old format (16 Nov sample) stay valid.

- Homepage: `https://www.abc.net.au/triplejunearthed` includes the newest 75 tracks
  (`tracksShowcase.discoverTracks`). The UI's "load more" button only reveals more of
  these; it makes no extra requests.
- Artist page: `https://www.abc.net.au/triplejunearthed/artist/<slug>` contains the full
  profile, up to 3 tracks, and the first page of reviews.

### Listing all artists

Checked 17 Dec 2026. There is no official full list we can use:
- **Sitemaps:** the ABC sitemap index (`/sitemaps/sitemap-index.xml.gz`) has one Unearthed
  sitemap, `sitemap-triplejunearthed-0.xml.gz`. Its 4,773 URLs are radio program
  episodes (`/triplejunearthed/programs/...`) plus a few articles. **No artist pages.**
- **Browse page** (`/triplejunearthed/music`): embeds the same newest-tracks showcase as
  the homepage (about 90 artists). Further results load from the Unearthed search
  service, which we don't use.
- **robots.txt:** the general rules allow `/triplejunearthed/`. The ABC blocks named
  AI crawlers and assistants (ClaudeBot, Claude-Web, anthropic-ai, GPTBot, ChatGPT-User
  and others), so AI tools must not fetch the site; the project's own crawler runs as
  `UnearthedExplorer` under the general rules.
- **Recently played** (`/triplejunearthed/recently-played`): only the latest 10 plays
  are in the page (`pagination.total` was 3,655 plays over 8 days); further pages load
  in the browser. Not useful on its own: episode tracklists cover the same plays.
- **Page formats are mixed:** artist pages, the homepage and the browse page use the new
  RSC format; recently played and program episode pages still use `__NEXT_DATA__`
  (a different ABC app, build `build-16de7acf`). `page_data.py` handles both.

Approach: discover artists from several seeds, then follow links between them.
1. **Program episode tracklists:** each episode page in the Unearthed sitemap holds the
   full tracklist for that broadcast (`documentProps.tracklistPrepared.items`, page
   size 200), and every play links to the artist's Unearthed page (`unearthedUrl`).
   The sitemap lists about 4,650 program pages, but not all are radio episodes:
   - Genre shows, about 45 each (Cadence, Spiral, Warehouse, In the Pit, Drift, Crush,
     Slow Burn, Always, New Music Hour, Flow State): radio episodes. The sample
     (Cadence, 16 Dec, one hour) had 20 plays from 20 artists.
   - `program-unearthed` (2,519): mostly **articles and audio clips** (feature artists,
     competition winners, countdown audio) with **no tracklist**, though articles
     link artists in their text. Checked on the 5 newest (17 Dec). 1,085 of them sit
     under `program-unearthed/triple-j-unearthed/<id>`: radio episode pages, but the
     newest (30 Aug 2026) had zero duration and no tracklist, so the show looks ended.
   - `unearthed-tops/tops` (1,043): Tops, a 30-minute show of new uploads. The newest
     (16 Dec) had 8 plays, all linked to Unearthed artists. Ids go back to 12284576,
     so older ones may predate tracklists. 331 more `unearthed-tops` pages have no show
     slug and artist names in the URL (older articles, probably).
   - The podcast (310): probably no tracklists.
   `crawl.py episodes` fetches only Tops and the genre shows by default (`--shows`):
   about 1,460 requests, roughly 7 hours at 15s+, instead of 4,350 for everything. If
   10 pages in a row from one group have no plays, it skips that group's older pages
   and remembers this in the state file (`exhausted`).
2. **Daily homepage snapshot:** the list holds the 75 newest tracks by upload date, but
   tracks only appear once approved, often days after upload. On 17 Dec it spanned 9 to
   16 Dec with only 7 tracks after 14 Dec. By 18 Dec a batch had been approved, and the
   list spanned 14 to 17 Dec: 68 of its 75 tracks were new, and it shared only 7 with the
   day before. So a daily snapshot (or twice daily) is needed. Even then, a track
   approved late with an older upload date can sort below the cut-off and never show.
   Artist re-crawls and tracklists cover those. Also builds the upload history noted
   above.
3. **Link-following crawl:** each artist page links to other artists through reviews
   (artists reviewing their tracks, and tracks they reviewed). One sample page linked
   9 other artists. Keep a queue of unseen slugs; every artist fetched adds more.
4. **Ask Unearthed** for an artist list or data access, as already planned.

Limits: older artists with no airplay in the sitemap's episodes, no recent uploads and
no review links will be missed. At one request per 15+ seconds a crawl manages about
5,000 pages a day, so a catalogue of tens of thousands of artists takes days to weeks.

### Fields available on an artist record

- **Profile:** name, slug, id, bio, summary, members, image, last modified date
- **Location:** `region` (e.g. "Brisbane") and `stateId` (e.g. "qld") as separate fields.
  No town or suburb field.
- **Discovery:** genres, `soundsLike`, `tags`, `favouriteArtists`, `currentlyLoving`
- **Flags:** `unearthedHigh`, `spamScore`
- **External links:** Spotify, Apple Music, Bandcamp, SoundCloud, YouTube, Instagram,
  TikTok, Facebook, Twitter, website. The build keeps only http(s) links with a real
  host name (they become hrefs on the page), repairing slash typos like `https:/x.com`
  and `http:x.com`. On the real data (20 Dec): 35,703 kept as given, 49 repaired, 40
  dropped (`spotify:` URIs, `https://instagram/name`, two links pasted together).
- **Tracks:** title, upload date, genres, `playedOn` (triple j / Unearthed / Double J),
  explicit flag, duration, artwork, audio URL; plus the Artist Pick.
  **Only 3 tracks per artist are shown, site-wide**, and they appear to be chosen by the
  artist (sometimes the latest, sometimes singles from different releases).
- **Reviews:** `reviewsOnArtist` (reviews of their tracks) and `reviewsByUser` (reviews
  they wrote), 20 per page. Fields: star rating, body, date, `featured`, reviewer
  (name, slug, `userType` such as fan or artist), track. Shown in the UI as
  "featured reviews"; ratings skew to 5 stars, so they are likely filtered by the site.

## Decisions so far

### Capture
- Save the **whole artist record** as-is. Decide what's useful later.
- Strip site-wide configuration (API keys, analytics settings) from saved files.
- Keep the first page of reviews only, unless the sample shows many artists exceed 20.
- **Recrawls (decided 19 Dec 2026):** saved artists are refetched when the raw files
  show our copy is out of date, plus an age-based refresh. See "Recrawls and history"
  under Phase 1 status. (`lastModified` is only visible after fetching, so it can't pick
  what to refetch. History records it, to show how often profiles really change.)

### Index shape
- **One document per artist** as the main search result.
- Tracks and reviews are compacted into summary fields on the artist:
  - latest shown track date, as a freshness indicator (a lower bound, since artists
    choose which 3 tracks appear)
  - play counts per station (triple j, Unearthed, Double J) across the shown tracks
  - combined genres from the artist and their tracks, weighted by how many tracks use each
  - featured review count (the average is of little use given the filtering)
  - track titles as a searchable list (gives song search without a separate track index)
  - Artist Pick title and link, for the result card
- **Not possible:** total track count and first upload date, because of the 3-track limit.
  A daily homepage snapshot could build up true upload history from now on.
- A separate track index is deferred until phase 1 shows it's needed.

### Location
- **Region keywords, not coordinates or distances.**
- Facets: state and region. Region appears to be a fixed list (16 seen in the sample,
  e.g. Capricornia, North Coast, Northern Tasmania), always paired with one state, so no
  normalising is needed. Confirm the full list in a larger crawl.
- Display regions with their state ("North Coast, NSW").
- Aliases for alternative and Indigenous place names (e.g. Naarm = Melbourne,
  Meanjin = Brisbane, Warrang = Sydney) as search synonyms.

### Genres and tags
- Genres are a fixed list of about 20 with internal codes (`r_b`, `hip_hop`); map these
  to display names.
- Tags are free text and messy, but hold the most useful detail: subgenres (uk garage,
  tech house, doom metal) and moods (uplifting, melancholy).
- Normalise tags: lowercase, split on `/` as well as commas, and map synonyms
  (ukg = uk garage; r&b, rnb = r_b; hiphop, hip-hop = hip_hop).
- Tags are searchable keywords, not a filter list, at least until a full crawl shows
  which values are common.

### Exploration (decided 17 Dec 2026)
The tool is for finding new music, not for search. Two use cases drive the design:

1. **Local artists in a style:** "more Brisbane artists that play hyperpop". Results are
   ranked to surface fresh new bands: latest upload, recent airplay, review activity.
2. **Related artists:** "I like this band, what else is like it?" An artist page lists
   similar Unearthed artists, each with the reason it's related, and every result can be
   the next step.

Search (artist name, region, style words) only finds the first artist or list.

**Freshness (decided 19 Dec 2026)** ranks use case 1, with style match counting double:
- **Upload recency:** 0 to 2 points, fading over about 2 months.
- **Recent reviews:** 0 to 2 points. Each review counts fully when new and fades over
  about 3 weeks (`reviewBuzz` in `build.py`). 20 reviews in the last 10 days score about
  1.7, so an artist can be fresh without a new upload.
- **Airplay:** a tie-breaker only (at most 0.2, from plays in the last 90 days). Radio,
  especially triple j, keeps playing popular older tracks, so it isn't a freshness
  signal. Lifetime plays and review totals don't count.
- The "fresh" badge means an upload in the last 45 days or a run of recent reviews
  (`reviewBuzz` of 4 or more). The "active within" filter uses uploads and reviews only.
- Duplicate reviews are left out. Only the newest 20 reviews are saved, so recent-review
  counts cap at 20. They are measured to the build date, so an artist crawled weeks ago
  looks staler than it may be. Re-crawling recently active artists will matter.

- **Not an explore dimension: radio shows and episodes.** The genre shows are broader than
  the genres people want. Episode tracklists are still crawled, for artist discovery,
  airplay counts and freshness.
- **Style is finer than the 23 genre codes.** "Hyperpop" is not a genre code and only 2 of
  281 artists tag it. Style matching combines normalised tags with Sounds Like references:
  a reference act inherits the tags of the Unearthed artists who cite it, so an artist who
  cites a hyperpop act matches "hyperpop" without using the tag.

### Related artists
Scored from several signals, strongest first, and each link shows why it was made.
In `build.py`, direct links (a review either way, or one artist naming the other in
Sounds Like) score 4 each. Shared references and shared tags score by rarity, scaled by
genre overlap so a shared mood tag alone can't link a folk singer to a hardcore band.
Tags that just repeat a genre (metal, indie) are left to the genre overlap.
- **Artist reviews:** an artist reviewing another artist's track (names shown, never the
  review text or rating; see Reviews). 320 of 1,945 reviews are
  by artists, giving 634 links. Where both artists are saved, 96 of 104 share a genre but
  only 48 share a state, so these are style links, not just local scene ones. (The earlier
  worry that artists review outside their genre doesn't hold up.)
- **Shared Sounds Like references:** 80% of artists fill it in (4 names on average), and
  149 of 281 already share a reference with another artist. That count grows with the
  crawl. References that are themselves Unearthed artists become direct links.
- **Shared normalised tags,** weighted by rarity (a shared "shoegaze" counts for more than
  a shared "indie").
- **Genre code overlap,** as a weak fallback.
- Still unused: favourite artists (3 of 281 filled) and currently loving.
- **last.fm (considered 17 Dec 2026):** `artist.getSimilar` is rejected. Chaining
  artist → reference → similar act → reference → artist drifts too far, and keeping a
  similar-artists list for every reference act is too much upkeep. `artist.getTopTags`
  for Sounds Like reference acts (style words for filtering only, never related links)
  is deferred: once the crawl is bigger, check whether style searches like Brisbane
  hyperpop still come up thin. If added: raw responses in `data/raw/lastfm/`, API key
  from an environment variable, check last.fm's API terms (attribution) first.

### External links
- Displayed on the result page only. Not used as filters.

### Reviews
- Reviews come from fans and other artists, and appear to be pre-filtered by the site.
  Use featured review count as a signal; keyword search on the text is optional.
- Remove duplicates (same reviewer, track and text posted seconds apart).
- Show at most a short excerpt publicly and link to the original; the text belongs to its
  writers. Keep ordinary users' names out of the public index, to stay clear of the
  site's user-content terms and of privacy issues.
- **Artist-to-artist review links (decided 17 Dec 2026):** a link may name both artists
  ("Tidal Hum reviewed Moss Arcade"), because artist profiles are public. The link never carries
  the review's text or star rating, and any excerpt shown elsewhere is never attributed to
  its reviewer, so the two can't be matched up.
- Few artists exceed 20 reviews, so fetching extra pages is cheap if needed.

### Deciding which fields to drop
- Wait for a larger, less biased sample. The homepage sample skews to recent and promoted
  tracks. Fields that look empty so far: `spamScore`, `currentlyLoving`,
  `favouriteArtists`, `unearthedHigh`. They stay in the raw files regardless.

## Crawling rules

- At least 15 seconds between requests, plus random jitter.
- Respect robots.txt.
- Back off on rate-limit or server errors, for at least as long as `Retry-After` asks; a
  site asking for more than 30 minutes stops the run. Stop after repeated failures.
- Only the site's failures count as failures (an HTTP error or network failure after
  retries, or a page the parser can't read). A local problem, such as a file locked by
  antivirus or OneDrive, or a bug in the crawler stops the run with its own error and
  the state saved, and is never reported as a robots.txt block (added 20 Dec).
- One crawl command at a time: each takes a lock (`data/state/crawl.lock`), held by the
  process, so a second run stops at once and a killed run leaves no stale lock.
- Identify the crawler in the User-Agent, optionally with contact details.
- Do not use Unearthed's own search service configuration found in the page data.

## Before going public

- Read the ABC's conditions of use regarding automated collection and republishing.
- Consider contacting the Unearthed team; they may support the project or offer
  better data access.

## Phase 1 status

### Scripts
- `scrape_sample.py` (retired 21 Dec, review C11): the first sampler, which saved the
  homepage's artists. `crawl.py homepage` and `artists` do the same and keep history;
  its `--force` overwrote records without it. Its homepage snapshots are still in
  `data/raw/homepage/` (with `sampledTracks`, which the build and planner don't read).
- `crawl.py`: the artist discovery crawler (see "Listing all artists"). Subcommands:
  `sitemap`, `homepage`, `episodes`, `artists` (network, 15s+ apart) and `status`,
  `rebuild` (offline). Every slug it sees goes into one queue in
  `data/state/crawl.json`; state is saved after each request, so it can be stopped with
  Ctrl+C and rerun to carry on. `--limit` and `--max-hours` bound a run; 5 failures in a
  row stop it, and an item that fails 3 times across runs is set aside. The state file
  is rebuildable from the raw files (`rebuild`). `episodes --shows` picks which
  sitemap groups to fetch (`program/show`, `program` or `all`; the default is the
  groups with tracklists).
  **Run one `crawl.py` command at a time** (including `homepage` and `rebuild`). Each run
  keeps the queue in memory and saves it after every request, so a second run's
  additions get overwritten. On 19 Dec this lost 47 homepage artists from the queue;
  `rebuild` (with no other run active) re-queues them from the saved files. A lock file was considered and left out for now.
  `homepage` saves every homepage section (since 19 Dec): the track lists plus
  `reviewsShowcase`, the latest 75 reviews (about 6 days). `due` plans recrawls and
  lists them (offline). `artists --recrawl first|none|only` picks whether recrawls run.
- `history.py`: the per-artist fetch history (see "Recrawls and history").
- `report.py`: summarises the raw files into `data/report.md` (reviews by their shape
  only: keys and reviewer types, never text, names or IDs).
- `page_data.py`: pulls the embedded JSON out of a page in either Next.js format
  (`find_props(html, key)`), plus artist/episode extraction and `artist_slugs()` for
  finding linked artists.
- **Slugs (validated since 20 Dec):** a slug is 1 to 100 of `a-z`, `0-9` and `-`, and
  may start with a hyphen (`-moss-arcade`). Slugs become file names and URLs, so
  `common.is_slug()` filters every slug read from page data. `crawl.py` and
  `history.py` refuse to build a path from anything else, and `build.py` leaves invalid
  ones out of the index. Invalid slugs in the state file are dropped on load.
- `common.py` (20 Dec, review Q1): what every script shares, so each exists once:
  project paths, the site's URLs, slug checks, times (`now_iso`, `stamp`, one date
  parser), saved files (`write_json` and `write_text`, atomic; `read_json` and
  `iter_json`), lookups into a raw artist record, and `split_list` (the report now splits
  lists the way the build does). `deploy.py` keeps its own list of publishable fields on
  purpose, as an allowlist a new build field has to be added to.
- `fetch.py`: the polite fetcher (robots.txt, 15s+ delay with jitter, back-off), shared
  by both scrapers. It raises `RobotsDisallowed` and, once
  retries run out, `FetchError`; timeouts and dropped connections are retried.
- `build.py`: the build step (offline, about 25s for 7,800 artists). Reads the raw
  artists and episodes and writes the site's files (see "Site data files" below).
  `--show SLUG` prints one artist's document. `build()` runs stages, each a top-level
  function with its inputs passed in (20 Dec, review K1): `load`, `normalise` (tags,
  Sounds Like, genres), `infer_styles`, `review_links` and `link_graph`,
  `related_artists` and `artist_document` per artist. It does:
  - tag normalisation: lowercase, hyphens to spaces, synonyms; drops place tags
    (including hashtag forms like "sunshinecoastmusic") and the artist's own name
  - Sounds Like normalisation: strips "for fans of:" lead-ins, merges near-identical
    spellings (difflib), ignores a leading "the"; splits entries joined with "and" or
    "&" ("Adele and Reneé Rapp") when every part is cited on its own by some artist, or
    when one part (3+ letters) is cited alone by 2+ artists and every other part is 2+
    words not starting with "the" ("Anna Kendrick & Fleetwood Mac"). Band names
    ("Catfish and the Bottlemen", "Boy & Bear", "Angus and Julia Stone") stay whole, as
    do entries cited whole by 2+ artists ("Nick Cave & The Bad Seeds"). 62 of 291 such
    entries split (20 Dec); still missed: a list whose uncited part is one word
    ("Mitski and quinnie")
  - inferred styles: a reference act inherits the tags of the artists who cite it, once
    at least 2 other tagged artists cite it
  - airplay (play count, last played) from tracklists; latest upload; review count and
    date
  - related artists, up to 24 each, with reasons (see "Related artists" for the
    weights); artists known only from review links become name-only "stubs" that link to
    Unearthed
  - nothing from fans and no review text or ratings reaches the index
- `site/`: the Dirtpile site (static HTML, CSS and JS, no dependencies). Run
  `py serve.py` and open http://127.0.0.1:8765/; the page fetches `/data/build/` and
  uses clean URLs (`/explore?place=Brisbane`, `/artist/moss-arcade`), so it needs serve.py
  locally (not file:// or a plain file server).
  **Local loads stalling (found 21 Dec):** on the dev machine, some local HTTP
  transfers stop partway (often the first after a pause) and are held for about 20 s,
  though serve.py has sent them in full. It isn't serve.py: a bare socket server sending
  the same bytes lost 38 of 100 when they looked like HTTP and 0 of 100 when they
  didn't. Antivirus scanning of local HTTP is the likely cause;
  an exception for `http://127.0.0.1:*` and `http://localhost:*`
  should end it. Small files never stalled, and gzip cut the rate about 3 times. So
  serve.py gzips the types the host does (read from hosting/.htaccess), and `getJSON`
  gives a try up after 6 s with no bytes arriving, rather than after a fixed 10 s (30 s
  for core.json), so a stall costs about 6 s instead of 20 to 30.
  Start box (artist, region or Indigenous place name, style), explore view (state,
  region, several styles with all/any, include inferred styles, active-within, sorts),
  and artist pages with related artists, the reason for each link, and a trail of
  where you've been.
  The code is ES modules in `site/js/` (21 Dec, review K2; it was one 650-line
  `app.js`): `main.js` starts it; `data.js` loads the build's files; `model.js` holds
  dates, freshness, style matching and reason wording; `router.js` handles URLs, links,
  focus and scroll; `home.js`, `explore.js` and `artist.js` draw the pages from
  `cards.js` and `marks.js`; `search.js` is the start box. Both boxes that suggest as
  you type (the start box and "add a style") use one component, `combobox.js` (review
  Q2). HTML is written only with the `html` template in `html.js`, which escapes every
  value unless it is itself `html`, and reaches the page only through `setHTML` and
  `addHTML`, which refuse plain strings (`tests/test_site_js.py` checks no other module
  writes HTML). `index.html` preloads every module, so they load at once rather than
  one level of imports at a time.

### Tests (added 20 Dec)

Two suites, both standard library only, both fully offline (fonts are self-hosted since
20 Dec). Neither touches abc.net.au or the host: fetching, ssh and scp are replaced.

- **Unit tests** (`py -m unittest discover -s tests -t .`, about 35s): `test_fetch.py`
  (delay, robots.txt, back-off, Retry-After, retried network failures),
  `test_page_data.py` (both page formats, malformed pages), `test_history.py`,
  `test_crawl.py` (queue state, every recrawl trigger, every command with a fake fetcher,
  Ctrl+C keeping progress, the lock, a corrupt state file, unreadable raw files, site
  failures vs. bugs, each recrawl trigger and saving one artist on their own),
  `test_build.py` (each build stage on its own, normalising, related artists, the site
  files, deterministic builds, links, an empty build, unreadable raw files),
  `test_common.py` (the shared helpers), `test_uncomment.py` (comment stripping), `test_deploy.py` (dist/ layout, the publishing and privacy
  guards, upload order, input checks, cleanup), `test_serve.py` (paths, traversal,
  `--dist`, the CSP, `.js` sent as JavaScript), `test_site_js.py` (modules preloaded,
  imports, HTML written only through `html.js`) and `test_report.py`.
- **Render tests** (`py tests/render.py`, about a minute): 8 screens (home, home with
  the start box open, explore, explore filtered, explore with no results, an artist, an
  artist with a very long name, a linked-only artist) at desktop (1280px) and mobile
  (390px) sizes, light and dark: 32 screenshots compared with approved baselines in
  `tests/render/baseline/`. Each screen is also checked for JS and console errors,
  failed requests, sideways scrolling and the right background for the mode, and
  `shardOf`, `freshness` and the related-artist wording in site/js are checked against
  build.py. The explore list is checked against a Python model of its rules
  (`tests/site_logic.py`: place, style matching, any/all, inferred styles, the recent
  filter, every sort) on about 25 filter URLs, plus Show more and the list coming back
  after Back; an artist, linked-only artist and details with markup in every field must
  show it as text. The controls are used as a person would (key presses and typing over
  DevTools): every filter menu, style chips, More filters, the style suggestions and the
  start box (arrows, Enter, Escape, a click), the state buttons, the info button, the
  related filter, the trail and the saved scroll position; and blocking each data file
  must give "Couldn't load the data", not a page stuck loading. Hostile URLs check
  that values from the URL are escaped (review S1), and odd ones (`/artist/%E0`,
  `/artist/constructor`) and a corrupt stored trail must still give a page (C9). Uses Edge (part of
  Windows) or Chrome headless over the DevTools protocol (`DIRTPILE_BROWSER` for another).
  After an intended change to the look, check `tests/render/output/report.html` (baseline,
  this run and changed pixels side by side), then `py tests/render.py --update`.
  `--real` runs the checks on the real build instead, without baselines.
- **Test data:** `tests/fixtures.py`, a small invented dataset (no real artists or
  reviewers) in the raw file shapes, built at a fixed time so screenshots stay stable.
  It covers review links both ways, Sounds Like naming a saved artist, a page that has
  gone, history, homepage snapshots, a duplicate episode and a linked-only artist.
- **Coverage (added 20 Dec):** `py tests/cover.py` runs the unit tests under coverage.py
  (lines and branches), prints the missed lines per file and writes
  `tests/coverage/index.html`; `--render` adds the render tests and, through the
  browser's own coverage, `tests/render/output/js-coverage.html` (also
  `py tests/render.py --coverage`). coverage.py is a dev-only dependency
  (`py -m pip install -r requirements-dev.txt`); nothing else needs it, and it's not
  part of `tests/run.py`. First run: Python 92%, app.js 82% of lines; after filling the
  gaps it showed (21 Dec): Python 97%, app.js 99%; the same for site/js after the module
  split. What's left is mostly `main()` printing, the non-Windows lock and a few
  fallbacks.
- **Run after every change (decided 20 Dec):** `py tests/run.py` runs whichever suites
  the changes since the last passing run affect (render tests only when the site,
  build.py, serve.py or their inputs changed), and returns at once if nothing did;
  `--all` runs them all. It runs automatically as Claude Code's Stop hook
  (`.claude/settings.json`: a failure keeps Claude working until fixed, but a failure
  Claude couldn't change is shown instead of looping) and as the git pre-commit hook
  (`.githooks/pre-commit`; after a fresh clone, `git config core.hooksPath .githooks`).
- **Lint (added 21 Dec, review Q8):** ruff, dev only like coverage.py, checks the Python
  for unused imports and names, undefined names, style errors and common bugs
  (pyflakes, pycodestyle and bugbear rules, set in `pyproject.toml`): `py -m ruff check`,
  `--fix` for the fixable ones. `tests/run.py` runs it as a third suite when the Python
  files change, if ruff is installed. Tests may assign lambdas, and `render.py`'s
  in-page JavaScript lines may run long.
- **Found and fixed by the tests (20 Dec):** a long unbroken word or URL in an artist's
  summary widened the artist page on mobile (now `overflow-wrap: break-word` on the
  body); `serve.py` served `data/raw` for `/data/build/../raw/...` (it now resolves the
  path before checking it).

### Design (decided 20 Dec, in progress)
Moving the site out of the prototype one step at a time. Mockups are in `site/design/`
(`directions.html`, `directions-2.html`, `directions-3.html` is the chosen one).

- **Name:** Dirtpile (it nods to "unearthed" without borrowing it). Renamed on 23 Dec from
  the working name, Topsoil, which had no good domain available.
  Considered: Radar, but Spotify's "Release Radar" is a well-known new-music playlist.
- **Look:** fresh and young, but not bold and blocky; steer clear of other music apps and
  of the Unearthed site (no green, no bold condensed capitals, no pill buttons, no
  artwork grids). Hierarchy from size and shades of ink rather than heavy weights;
  hairlines; asymmetric geometry (cut corners, angled edges).
- **Type:** Syne for the name, headings and artist names; DM Sans for text. To be
  self-hosted before hosting (both are open-licensed).
- **Colour:** off-white page (`#f3f3f0`) and near-black ink in shades; a lemon heading
  block with an angled corner; coral for "fresh" and recent reviews; violet corner
  triangle. A dark mode with the same structure (`#121117` page, `#1c1b22` tiles).
- **Lists: tight tiles.** White tiles 5 px apart, cut at the bottom right in the
  colour of the mark's first shape, balancing the genre mark at the top left. About 6.4
  artists per phone screen. One row layout that adapts to its own width: activity on
  the right when wide, one line under the name when narrow.
- **Genre marks** (in place of artwork): each genre a shape, laid out by the slug.
  **Colour by tag (decided 20 Dec):** each shape's colour comes from one of the artist's
  own tags (rarest first, no two shapes alike), not from the genre, so a list of
  artists with the same genres no longer looks alike. The shapes still show the genres.
  Variations tried in `site/design/marks.html`: composition picked by the name (one big
  cropped shape, a row, stacked, split background) and a small pattern from the rarest
  tag. Not used for now; the composition one is the next step if lists still look
  alike. The tag pattern is too small to notice at tile size.
- **Applied to `site/` (20 Dec):** name, fonts, colours, light and dark mode (follows
  the system setting), tiles with genre marks, the lemon heading block on every page, a
  favicon and an "independent, not affiliated with the ABC or triple j" footer. Page
  layouts are unchanged. Fonts are self-hosted (see Hosting).
- **Home page (decided 20 Dec):** heading, then a national fresh list, then states,
  then styles.
  - Fresh list: the 8 freshest artists nationally (4 on phones, hidden by CSS), worked out by the build and stored in
    home.json (`fresh`, as core rows), so it shows before core.json loads. It is the top
    of the unfiltered explore list (`freshness()` in build.py and site/js/model.js must match), and
    its "See all" link replaces the old "See what's fresh" button. National, not
    regional: a region click already gives the local fresh list, so a regional home list
    would need a region picker and a stored preference for no real gain.
  - States: 8 buttons with two hit areas. The name opens the state's list; the arrow
    opens a panel with the state's regions (one state at a time; ACT has no arrow, as it
    has one region). State counts come from home.json (`states`), so they match the
    explore filter.
  - Styles: unchanged, the 60 most used nationally, at the bottom.
- **State colours (20 Dec):** one colour per state, no repeats: the five genre colours
  plus three added for states only (mint #3fd3a0, amber #ffad33, lilac #c4a3ff; slightly
  deeper in dark mode). NSW sky, VIC violet, QLD coral, WA lemon, SA rose, TAS mint, ACT
  lilac, NT amber. Used for the open state and its regions panel on the home page
  (including the colour fill after a short last row, kept by choice), and for the
  heading block of a list filtered to a state or one of its regions (other headings stay
  lemon). Dark ink on each colour, white on violet.
- **Explore filters (decided 20 Dec):**
  - One bar: Place, styles, "More filters". About a quarter of a phone screen.
  - Place: one picker, "Anywhere", then each state ("All of Queensland") with its
    regions. In the URL as `place=` (a state code or a region name).
  - Styles: chips plus an "add a style" box with its own suggestions (best match, then
    most used, with artist counts), not the browser's datalist.
  - More filters: Match (all or any), Active within, and the Sounds Like switch. Always
    there behind the toggle; any that is set also shows as a removable chip under the
    bar, with "Clear all".
  - Sort: in the heading's count line, since it orders the list rather than filtering it.
    An "i" button beside it (21 Dec) opens a panel under the heading explaining
    freshest first, the double weight of style match, the fresh label and the other
    sorts, after testers asked how the list was ordered. It stays open while filters change.
  - 50 artists at a time (`PAGE_SIZE` in site/js/explore.js), with "Show 50 more" rather than
    loading on scroll, so the footer stays reachable. Back returns to the same spot,
    with the same number shown (scroll position and count kept in history.state).
- **Artist page (in progress, 20 Dec):** two sections, this artist then related artists.
  - Heading block in the artist's state colour, with a large genre mark on the left
    (96px, 64px on phones) standing in for artwork.
  - One button, "Listen on Unearthed" (it opens the artist page, not a track, so no
    track name), and "More like this in <region>". Buttons wrap freely: long region
    names would not fit side by side.
  - Style: own genres and tags, then the styles derived from Sounds Like as dashed chips
    with an "i" button that opens a general explanation (not one per chip).
  - Sounds like as plain text, with the artist's links as one line of small links under
    it; tighter spacing in this section.
  - Related list filter: "All · Connected · In <region>" toggles with counts, each shown
    only when it narrows the list. Connected means they reviewed each other or one names
    the other in Sounds Like. Not kept in the URL.
  - Related artists stay one list, all shown (24 at most): it is short, and each tile
    already shows place, tags and why it is related. Rejected: splitting it into groups
    (Connected, same region, Similar), showing part of it, and moving it above the
    artist's details (they belong with the artist).
  - Facts row: latest upload; "25 radio plays" over "last 4 days ago"; "8 reviews" over
    "last 2 days ago". No "plays since <date>" (nearly every artist shows the same start
    date) and no "played on" stations (not relevant here; the Unearthed page shows it).
    The build no longer writes the stations or the artist's pick (track name) to the
    detail shards.
- **Accessibility and small fixes (20 Dec):**
  - Contrast to WCAG AA (4.5:1 small text, 3:1 large): light-mode grey text darkened
    (`--ink3` #6a6973; dark #8b8a96); coral and violet used as small text get deeper
    shades in light mode (`--coral-text`, `--violet-text`); heading soft words at 62%
    and count lines at 85% of the heading ink; Victoria's heading violet deepened to
    #5a3ee8 so white text passes.
  - Keyboard: a new page moves focus to its heading; a filter change keeps focus on the
    control; a focused tile shows a ring (its cut corner would hide an outline).
  - Screen readers: both suggestion boxes are comboboxes with the highlighted option
    announced; the result count is announced after a filter change.
  - Tab titles per page ("hyperpop in Brisbane · Dirtpile", "Moss Arcade · Dirtpile").
  - Data requests give up after 10 seconds a try (30 for core.json) and try again, so
    a stalled request doesn't hang the page.
- **Loading (21 Dec):** on a slow connection the page showed only a small "Loading
  artists…" line (or nothing, before home.json). Now the heading block with a loading
  message and five empty pulsing tiles shows until home.json loads (static, in
  index.html) and while core.json loads (main.js). No h1, so it never takes focus.
- **Terms and credit (21 Dec):** a `/terms` page (`site/js/terms.js`) with terms of
  use and privacy in plain language: not affiliated with the ABC, where the data comes
  from and that it can be wrong, artists' work stays on Unearthed, corrections and
  removal by email to hello@dirtpile.au, no cookies/analytics/tracking (only the
  artist trail in sessionStorage, plus the host's server logs), no warranty with the
  Australian Consumer Law carve-out. The footer links to it and to the maker's portfolio
  ("Made by Jareth", https://jareth.vanbone.com). Not legal advice; reviewed by the user.
- **Share cards (decided 21 Dec):** an artist's link-preview image is the artist page in
  miniature: the heading block across the top in the state colour (cut corner at its
  bottom right, inside the image; never at the image's own corner, which looked broken
  inside a preview's rounded box), the genre mark at 170px beside the name and place,
  then the Style section (genre chips, own tags, dashed Sounds Like styles, one row each,
  chips that don't fit dropped whole), then the logo and "Sounds like" along the bottom.
  The name takes the largest size that fits on one line (100 or 84px), else two lines
  at 66px, so the block is never taller than that. Text is large: previews show the
  image at about a third of its size. Rejected (mockups 21 Dec): the mark as the hero
  with a white tab behind the logo; the whole card in the state colour (too bold on
  some colours); the site page with a state band (good balance, too little colour);
  a poster with the mark on a colour panel (uneven, cluttered on the left).
- **Place and style cards (decided 22 Dec, layout H):** the artist card's banner without
  the mark (kind, "Region · QLD", the name, "863 local artists"), in the state colour,
  or for a style a colour picked by its name; then its four freshest artists, one line
  each with their mark: genres for a place, where they're from for a style, cut with
  "…" when long. The list's label runs up the left gutter so the rows can be large; it
  says "Fresh right now" when all four are fresh (the site's badge), else "Latest" (a
  small region's newest may be years old). Rejected: top styles and a genre mix bar
  (every place is mostly indie, pop and rock, and every style mostly Melbourne, Sydney
  and Brisbane, so the cards would all say the same); a wall of artists' marks (marks
  alone say too little for half the card). Mockups: `site/design/share-collections.*`.
- **Genre icons (21 Dec):** each genre chip, on the artist page and on share cards,
  starts with the genre's shape in the colour it has in the artist's mark
  (`genreIcon` in `marks.js`; grey circle for a genre without a shape), so the chips
  explain the mark.
- **Home intro wording (21 Dec):** "then explore artists like them", not "follow related
  artists", which read like a follow feature.
- Still to decide: hosting.

### Site data files (decided 20 Dec)
The full crawl (7,767 artists) made a single `explore.js` of 28.5 MB (4.6 MB gzipped),
70% of it related-artist lists. `build.py` now writes:

| File | Size (gzipped) | Loaded |
|---|---|---|
| `data/build/home.json` | 335 KB (106 KB) | first: regions and styles with counts, artist names for the start box, linked-only artists, and the build folder name |
| `<version>/core.json` | 2.1 MB (546 KB) | in the background after the home page, and before any explore view: one row per artist with the explore fields (`CORE_FIELDS`) |
| `<version>/details/NN.json` | 37 KB (10 KB) each, 256 files | when an artist page opens: summary, Sounds Like, links, related artists |

- Related artists point at core rows by position, with the score x 100 and reasons as
  codes plus a term (`[1]`, `[4, "Olivia Rodrigo"]`); the site words them (`REASONS` in
  `site/js/model.js`, `reason_text` in `build.py`).
- The shard is an FNV-1a hash of the slug, the same in Python and JS.
- Each build goes in a new folder named by its time, and `home.json` is written last,
  so an open page never mixes two builds. The newest two folders are kept (locally;
  the host keeps more, see Hosting).
- Style suggestions only include terms used by at least two artists; any term still
  works as a filter.
- The site asks for a file again (3 tries) after a dropped connection, a stall or a 5xx,
  but not after a 4xx or a file that isn't JSON, which won't change on a retry (21 Dec,
  review Q6).
- Dropped from the output: track titles (unused) and Unearthed URLs (built from the slug).
- Considered and rejected: separate lists per region and style, fetched and merged in
  the browser. A Brisbane query would load 43 KB instead of the 546 KB core, but the
  biggest style lists (indie 255 KB, pop 235 KB) are most of the core anyway. The lists
  would also have to copy the site's style matching exactly (parts of words, inferred
  styles, all/any), related cards and shared links need any artist's row, and the site
  would need to track which lists it holds. Worth revisiting only if the core grows past
  about 1 to 2 MB gzipped; region lists alone would be the cheap first step.

All use only the Python standard library (coverage.py and ruff, for `tests/cover.py`
and the lint, are dev-only exceptions). They need Python 3.12 or later: the render tests
use 3.12's f-strings, and the lint checks for that version (`target-version` in
`pyproject.toml`). Developed on 3.15.

```
py report.py

py crawl.py rebuild                       # queue artists linked from files already saved
py crawl.py sitemap --contact you@example.com
py crawl.py homepage --contact you@example.com
py crawl.py episodes --max-hours 8 --contact you@example.com
py crawl.py artists --max-hours 8 --contact you@example.com
py crawl.py status

py build.py                               # then: py serve.py, and open http://127.0.0.1:8765/
py deploy.py --upload --host user@host --dir public_html/site    # publish (see Hosting)
```

A problem that ends a command (a missing sitemap, a build deploy.py won't publish, a
second crawl running) is raised as `common.Abort` with a message for the person running
it; only each script's `main()` turns it into an exit, so the functions can be called
and tested without ending the process (21 Dec, review C4).

The scripts find `data/` from their own folder, so they work from any folder. If the raw
files give no artists, build.py writes nothing and keeps the last build, and deploy.py
refuses to publish a build with no artists (added 20 Dec; before, running build.py from
another folder wrote an empty build).

Extra raw output from `crawl.py`: `data/raw/sitemap/<timestamp>.json` (episode URLs),
`data/raw/episodes/<program>/<id>.json` (the page's `data` block: episode details and
`documentProps.tracklistPrepared`, about 60 KB each), homepage snapshots (all sections
since 19 Dec, about 215 KB; earlier ones only `tracksShowcase`; the retired
`scrape_sample.py`'s snapshots keep a trimmed version) and `data/raw/history/<slug>.json` (fetch history).

### Recrawls and history
`crawl.py artists` plans recrawls at the start of each run (`plan_recrawls`, about 5s
for 6,000 artists, offline). Each trigger is its own function yielding
`(slug, reason, triggered)` (`homepage_triggers`, `played_triggers`, `reviewed_triggers`,
`age_triggers`), merged by `due_recrawls` (20 Dec, review K3). It does triggered recrawls first, then new artists (including
ones found during the run, so `--max-hours` rather than the start queue sets the run length), then
age refreshes. A trigger only fires on evidence newer than our saved copy, so it clears
once the artist is refetched:

| Reason | Evidence |
|---|---|
| upload | a homepage snapshot after our fetch lists a track we don't know |
| review | a homepage review of their track, posted after our fetch, that we don't have |
| popular | their track is popular or track of the day, and our copy is over 7 days old |
| played | a track title we don't know was first played after our fetch |
| reviewed | another artist's page shows a review of their track posted after our fetch |
| age | last activity (upload or review) within 60 days: every 28 days; within 180 days: every 75 days; otherwise yearly |

404s are kept in the state file, apart by kind since 21 Dec (review Q3; an older
`missing` list is split when the state loads): `missing_artists` (slug and time, for
artists never saved), which go back in the queue after a year, and `missing_episodes`
(episode URL and time), which aren't asked for again. An artist that 404s on a recrawl
keeps its raw file, gets a 404 entry in its history, and is left out of the build.

**History** (`data/raw/history/<slug>.json`, written by `history.py`): one entry per
fetch, with the fetch date, `lastModified`, counts (tracks shown, total reviews, total
reviews written), which profile fields changed, and what dropped off since the previous
fetch: tracks (id, title, dates, genres) and reviews (id, date, track, reviewer type,
reviewer slug for artists only). No review text, ratings or fans' names. It's raw data,
since it can't be rebuilt once a record is overwritten. Artists saved before 19 Dec get
a seed entry from the old record on their first recrawl. A fetch's entry is written
before its raw file, so if the run stops between the two, the next fetch replaces the
entry for the file that was never saved (21 Dec, review C5).

`build.py` merges history and homepage snapshots into each artist: known tracks (titles,
latest upload), review dates for freshness (deduplicated by id) and artist review links.
A review seen on the homepage counts towards freshness before the artist is refetched.

### Sample results (16 Nov 2026, 58 artists from the homepage)
- Region and state: 100% filled, clean, fixed-looking list.
- Tags: 79% filled, messy but rich in subgenres and moods.
- Sounds Like: 76% filled, rarely shared between artists.
- External links: Instagram 86%, Spotify 81%, YouTube and Apple Music 52%.
- Tracks: maximum 3 per artist, site-wide.
- Reviews: 36 of 58 artists have featured reviews; ratings mostly 5 stars; 2 artists
  over 20.
- Caveat: the sample skews to new and promoted uploads.

### Crawl results so far (17 Dec 2026, 281 artists, 224 episodes)
- Regions: 31 seen, still a clean fixed list paired with a state. Melbourne and Sydney
  hold half the artists.
- Genres: 23 codes; artists pick at most 3 (204 of 281 use all 3).
- Tags: 228 artists have them, about 6 each, 677 distinct values (lowercased, split on
  commas), 49 used by 5+ artists. Spelling variants are common (indie pop, indie-pop;
  singer songwriter, singersongwriter).
- Sounds Like: 224 of 281 filled, 729 distinct names, mostly famous acts. Some names have typos.
- Reviews: 1,945 saved (1,625 by fans, 320 by artists). 72 artists have reviewed others.
- Track credit fields (`producer`, `writer`, `performers`, `lyrics`) are empty too.
- New-format track fields `mood`, `language`, `tags` and `year` are **empty on every
  track** and `instrumental` is always false: no use for search.
- Airplay (from episode tracklists, Sep to Dec 2026): 1,383 distinct artists played.
  Plays per artist: 464 once, 113 ten or more times. 657 artists were played on 2+
  shows. Each genre show has a distinct genre profile (In the Pit: punk, metal,
  hardcore; Cadence: R&B, hip hop; Warehouse: dance, electronic; Slow Burn: indie,
  folk). 21% of played tracks aren't among the artist's 3 shown tracks, so tracklists
  also recover track titles the artist page hides.
- Uploads skew to 2025 and 2026, because airplay and the homepage favour recent music.

### Next steps
1. Try `crawl.py` on the live site with small `--limit` runs (tested offline only on
   saved pages, 17 Dec), then run the full episode pass and artist queue.
2. Schedule `crawl.py homepage` daily (it now also feeds recrawls and freshness), plus
   `sitemap` and `episodes` weekly for new episodes, then an `artists` run.
3. Run a larger, less biased sample to confirm the region list and decide field drops.
4. Fix the raw JSON format and the index document schema.
5. ~~Write the build step~~ (done 17 Dec: `build.py` and the `site/` prototype). Next,
   tune it as the crawl grows: check related links on artists you know, weights in
   `build.py` (`REVIEW_WEIGHT`, the 0.6 and 0.4 multipliers), and whether inferred styles
   hold up.
6. ~~Phase 2: choose hosting, then build the explore website from the prototype.~~
   (live 21 Dec, moving to https://dirtpile.au; see "Hosting").
   The site data is already split for static hosting (20 Dec, see "Site data files").
   Raw files are fine as they are: 205 MB of artists (24 KB each), 82 MB of episodes.

### Hosting (decided 20 Dec)

A static site at **dirtpile.au** (decided 23 Dec; first live on a vanbone.com subdomain),
on the user's existing shared hosting (Apache, SSH). Rejected: Cloudflare Pages and Netlify (no need with hosting
already paid for); Datasette and a search server (the static site already does what's
needed).

- **Publishing:** crawl, then `py build.py`, then `py deploy.py --upload --host user@host
  --dir <folder>` (or set `DIRTPILE_SSH` and `DIRTPILE_DIR`). deploy.py assembles `dist/` (the site with styles renamed by a
  hash of their contents and the modules in `js/<hash>/`, a folder named by a hash of
  them all, so their relative imports work unchanged, `hosting/.htaccess` and `robots.txt`, and the
  latest build's data), checks that the data has only the fields the site publishes,
  and uploads over SSH with the user's key (Windows' ssh and scp; no password stored).
  Upload order keeps the live site whole: new data folder (temporary name, then
  renamed), hashed files, home.json, index.html. The host keeps the newest two data
  folders, and drops older data folders, hashed files and module folders a week after
  they stopped being live (never the live ones; see Caching for why).
  The site folder on the host comes from `--dir` or `DIRTPILE_DIR`
  (no default, 23 Dec: this repo doesn't name it).
  Before any ssh or scp call, deploy.py checks its inputs, because they go unquoted
  into remote commands that include `rm -rf` (added 20 Dec): the data version must be a
  build folder name, `--dir` a plain folder under the home folder (no `..`, `~`, spaces or
  leading `/`), and `--host` a `user@host` or ssh alias that doesn't start with `-`.
- **Privacy check at deploy (added 20 Dec):** after the field check, deploy.py reads
  the raw files (about 3s) and stops if the build holds any fan reviewer's ID, any review
  ID, or review text: a whole review of 40+ characters or any 60-character run of one,
  ignoring case, spacing and URLs, in any field. Every linked-only artist (stub) must be
  a slug the raw data shows as an artist. Two things are deliberately not matched:
  fans' display names (on the real data, 581 equal an artist's name, a tag or a Sounds
  Like act) and an artist's own summary as the build publishes it, which can share
  copy with a review (on the real data: a bio and a fan review quoting one another, and
  promo text two acts share with a review). Short reviews ("love it") aren't matched
  either, since they're ordinary words.
- **No comments on the public site (added 22 Dec):** the comments in site/ name the
  project's scripts and local setup (deploy.py, serve.py, build.py), which visitors have
  no need to see. deploy.py strips them from index.html, style.css and the modules
  (`uncomment.py`; nothing is renamed or minified, so the served code still reads
  plainly) and hashes what it publishes. The JavaScript pass reads strings, templates and
  regex literals as such, and stops the deploy on text it can't read. The load-error
  message no longer tells visitors to run build.py; it says to reload.
- **Test before publishing:** `py serve.py --dist` serves exactly what would be uploaded.
- **Link previews (added 21 Dec):** Discord, Slack and the like read a page's HTML
  without running its script, so every shared link showed the site's own title.
  deploy.py now writes `artist/<slug>.html` for every artist: index.html with that
  artist's title ("Moss Arcade · Dirtpile"), a description built from what the artist page
  shows (genres, place, up to 4 tags, the first 3 Sounds Like acts; nothing dated, no
  review text), `og:url` and a canonical link. `.htaccess` serves it for `/artist/<slug>`
  when it exists (plain slugs only, `[a-z0-9-]+`, as deploy.py's `SLUG_RE`), and
  index.html otherwise; serve.py `--dist` does the same. They go up as one tar archive,
  unpacked into `artist.part` and swapped in with index.html (about 7,800 files, 30 MB).
  The site's own pages use one Dirtpile card, `site/share.png` (1200x630), drawn from
  `site/design/share-card.html` by `py tools/share_card.py`. Explore links with more
  than one place or style in them keep it. After the first upload, check
  `curl -s https://dirtpile.au/artist/<slug> | grep og:title`.
- **Artist share cards (added 21 Dec):** each artist page's preview image is its own
  card (design: Design, share cards), `cards/<slug>.<hash>.png`. `cards.py` draws them
  at deploy with headless Edge or Chrome from `site/cards/card.html` (local only, never
  published), reusing `marks.js` and the real fonts, so the card always matches the
  site; no image library needed. The hash covers what the card shows (`card_inputs`:
  name, place, genres, up to 8 tags and 8 Sounds Like styles, 3 Sounds Like acts) and
  the files that draw it, so the name changes with the image (cached for a year) and
  only new or changed artists are redrawn. Python passes each card's data to the page
  (`drawCard`), so the page makes no data requests while drawing. Drawn images are kept
  in `data/cards/` between deploys (others deleted).
  - Speed: Edge takes about a second per screenshot however simple the page, so 6
    browsers draw side by side (`WORKERS`; 12 didn't all start): about 0.25s a card: 32
    minutes for all 7,774 (21 Dec), after a design change. They load the page one at a time,
    as the local server stalls when several load at once. A run that stops keeps what
    it drew.
  - Upload: only images the host lacks (one archive), before the artist pages; a list
    of the images in use goes up too, and the rest are deleted after the swap. About
    48 KB each, 375 MB for every artist (21 Dec). Each upload says how many go up, split
    into changed (the host has that card under another hash) and new. Nearly all of them
    changed means something renamed every card: any edit to the files that draw them
    does, including all of `style.css`, even if the images look the same.
  - `py cards.py <slug> ...` draws some to `data/cards/preview/` to look at; so do
    `place:Brisbane`, `place:VIC` and `"style:hip hop"`.
  - `headless.py` holds the browser driver and local server, shared with the render
    tests, which also draw two fixture cards against baselines.
- **Place and style previews (added 22 Dec):** an explore link to one place or one style
  alone (`/explore?place=Brisbane`, `?place=VIC`, `?style=shoegaze`) gets its own
  preview too: `groups.py` lists every state, region and style with 10+ artists
  (`STYLE_MIN`; 466 on 22 Dec: 59 places, 407 styles), each with the explore page's own
  list (same rules and order, checked against `tests/site_logic.py`). deploy.py writes
  `pages/<kind>/<slug>.html` for each (title as the page sets it, a description with
  the count and the first three artists, og:url the explore URL) and its card
  (`cards/<kind>_<slug>.<hash>.png`; "_" is never in an artist slug).
  - Finding the page: explore URLs carry the place or style in the query, which plain
    file paths can't. `.htaccess` maps a value of one to four plain words, however the
    browser escaped the spaces ("+" from the filters, "%20" from links), to
    `pages/<kind>/<words joined by "-">`, then serves that path's `.html` if it exists,
    as for artists. The few values with other characters (`r&b`, `80's`,
    `Mid West & Wheatbelt`) get one exact rule each, written into `dist/.htaccess` by
    deploy.py at its marker line. Anything else in the query (a second style, a sort)
    gets index.html. `tests/test_groups.py` runs the rules on each way a URL can be
    escaped; serve.py `--dist` does the same as the host. The folder is `pages/`, not
    `explore/`: a folder named like the page path could make Apache add a slash.
  - Fresh lists change with each build, so some cards are redrawn each deploy (about
    470 in all, a few minutes).
- **Clean URLs:** `/explore?...` and `/artist/<slug>`; `.htaccess` sends every page path
  to index.html, but not `/data/` (a missing data file is a 404). serve.py does the same
  locally.
- **Caching (.htaccess):** hashed files and versioned data folders for a year; gzip
  for JSON, CSS and JS; HTTPS redirect.
- **Faster loads (decided 22 Dec):** measured on the live site, every request to
  the host costs about 240 ms and it speaks only HTTP/1.1 (six requests at a time).
  Deploys come at most twice a day and the latest isn't critical, so:
  - Pages (index.html, artist and group pages) are cached for an hour, then up to a
    day more from the cache while the browser checks for a new one
    (`stale-while-revalidate`), so a repeat visit draws without waiting on the host.
    They were checked every time before.
  - Each page names the data version it went out with (`<meta name="data-version">`,
    added by deploy.py) and loads `data/build/<version>/home.json`, a copy in the
    never-changing folder. A cached page always gets the data it was published with.
    The top-level home.json stays, checked every time, for pages from before.
  - So a cached page always finds its files, each deploy first marks what the live
    page uses (its modules, styles, fonts and data folder) as changed now
    (`retire_live`), and the cleanup removes things a week after that, not a week after
    their upload. Before, a module folder that had been live for months could go the
    moment a new deploy replaced it. The newest two data folders always stay.
  - The page preloads its home.json and core.json (core at low priority) and the two
    Latin fonts every page uses, so they start with the modules instead of after them
    (home.json started at about 2.6 s on a first visit).
  - deploy.py writes a gzip -9 copy beside each data file, which .htaccess serves to
    browsers that take gzip: core.json goes from 836 KB with the host's own gzip to
    about 560 KB. Brotli would be smaller still but needs a dependency.
  - Not done: bundling the 13 modules into one file (saves about two round trips on a
    first visit, but needs a bundler), and a CDN with Australian servers in front of
    the host (the biggest win, but DNS would move to the CDN).
- **Content-Security-Policy (.htaccess, added 20 Dec):** script only from the site
  itself (no inline or eval'd script), styles and fonts from the site only (no Google or
  other hosts since fonts went self-hosted), the `data:` favicon, and inline `style=` attributes only (for the
  card colour). No framing. serve.py sends the same header (read from `.htaccess`), so
  local pages and the render tests run under the live policy, and any violation fails
  a render test. Anything new the site loads (a CDN script, images from elsewhere) needs
  the policy changed first.
- **Self-hosted fonts (20 Dec):** Syne and DM Sans (both OFL; licence texts beside them)
  as the variable `.woff2` files Google Fonts served, Latin and Latin Extended for each,
  in `site/fonts/`, with `@font-face` rules (`font-display: swap`, Google's
  `unicode-range`s) at the top of `style.css`. No requests to
  Google. deploy.py names each `.woff2` by a hash of its contents and rewrites the URLs in
  style.css, as it does for the code and style.css: `.htaccess` caches `.woff2` as immutable for a
  year, so a replaced font must get a new name (a shorter cache time would cost every
  repeat visit a revalidation for files that almost never change). Latin Extended (added
  20 Dec) covers 11 artist names with macrons or carons (ā, ū, Ž...) and a
  few tags and bios; browsers fetch it only on pages showing such a character. Greek,
  CJK, symbols and emoji still fall back to the system font, as they did with Google.
- **HSTS (.htaccess, added 21 Dec, once the certificate was on):** browsers that have
  visited use HTTPS only, for a year. This host only: no `includeSubDomains` or `preload`
  (they would reach any other names under the domain, and preload is hard to undo). serve.py doesn't
  send it (local pages are plain HTTP). The certificate is Let's Encrypt, from the
  host (90 days, renewed by the host; dirtpile.au needs its own). If it lapses,
  visitors can't click past the warning, so that renewal matters.
- **Not yet:** analytics (none for now).
- **Setup on the host (done by hand):** point the domain at the host and at the site
  folder, turn on SSL once it resolves, add an SSH key for deploys, and set up the
  contact address.
- **Artist summaries:** up to 300 characters of the artist's own Unearthed bio, kept for
  now (decided 20 Dec); a shorter excerpt with a link is the fallback if that's a
  concern.
