# Unearthed Explorer

An exploration tool for finding new music in public triple j Unearthed artist data:
local artists in a style, and networks of related artists (search only finds a starting
point). The full plan, decisions and sample findings
are in `readme.md`. Read it before making design changes, and update it when a decision
changes.

## Current stage

Phase 1 (raw capture, build step, the Dirtpile site) is done. Phase 2 is live: the static
site is public on shared hosting, moving to https://dirtpile.au (readme, Hosting), with every
fix from the December code review deployed. Uploads change the public site, so only on
the user's say-so.

## Layout

- `crawl.py`: resumable artist discovery crawler (sitemap, homepage, episode
  tracklists, review links) and recrawler (`due`, triggers in readme); queues in
  `data/state/crawl.json`. Run one command at a time.
- `report.py`: summarises the raw files into `data/report.md`.
- `page_data.py`: extracts embedded page JSON in both Next.js formats (old
  `__NEXT_DATA__` and the current React Server Components payload), and linked artists.
- `common.py`: what every script shares: paths, URLs, slugs, times, saved JSON files
  (atomic writes, one reader), raw record lookups and list splitting.
- `fetch.py`: polite fetcher, shared by the scrapers.
- `history.py`: per-artist fetch history (what each recrawl no longer shows).
- `build.py`: offline build step, raw files to `data/build/home.json` plus a versioned
  folder with `core.json` and 256 `details/NN.json` shards (styles, airplay, related
  artists with reasons). Builds are deterministic apart from time-based fields.
- `site/`: the Dirtpile site (look in readme, Design), fetching `/data/build/`, with
  clean URLs; mockups in `site/design/`. Code is ES modules in `site/js/` (entry
  `main.js`); write HTML only with `html.js`'s escaping `html` template. Run `py serve.py` and open
  http://127.0.0.1:8765/ (it serves site/ and data/build/ like the host does).
- `deploy.py`: assembles `dist/` (site with hashed file names, `hosting/` files, latest
  build, all of it less comments, a copy of the page per artist (`artist/<slug>.html`) and per place and style
  (`pages/`) for link previews, each with its share card) and uploads it over SSH (`--upload --host user@host --dir <folder>`). Never upload without
  the user asking: it publishes to the public site.
- `uncomment.py`: strips comments from the site's HTML, CSS and JS at deploy (the public
  site shows no notes on the project's scripts or setup).
- `cards.py`: draws the share cards (link-preview images) at deploy, in headless Edge or
  Chrome from `site/cards/card.html`, cached in `data/cards/`; `py cards.py <slug>` (or
  `place:Brisbane`, `style:shoegaze`) draws some to `data/cards/preview/` to look at.
- `groups.py`: the places and styles that get their own preview page and card (explore
  links to one of them), and the `.htaccess` rules that find those pages.
- `headless.py`: the headless browser driver and local site server (render tests, cards).
- `tools/share_card.py`: redraws `site/share.png`, the site's own link-preview image,
  from `site/design/share-card.html`.
- `hosting/`: `.htaccess` (clean URLs, caching, gzip, HTTPS) and `robots.txt` for the
  Apache host.
- `tests/`: unit tests (`py -m unittest discover -s tests -t .`) and render tests
  (`py tests/render.py`; `--update` accepts new baselines after checking
  `tests/render/output/report.html`), on the invented dataset in `tests/fixtures.py`.
  Run `py tests/run.py` after every change (it picks the suites the change affects); it
  also runs as a Stop hook and git pre-commit hook (readme, Tests). `py tests/cover.py`
  measures coverage (coverage.py, dev only: `requirements-dev.txt`). Lint is ruff, dev
  only too (`py -m ruff check`, rules in `pyproject.toml`); `tests/run.py` runs it when
  installed.
- `data/raw/artists/<slug>.json`: one raw artist record per file (source of truth).
- `data/raw/homepage/<timestamp>.json`: homepage snapshots (track lists, latest reviews).
- `data/raw/history/<slug>.json`: fetch history per artist; raw (not rebuildable).
- `data/raw/episodes/<program>/<id>.json`: radio episode pages with tracklists.
- `data/raw/sitemap/<timestamp>.json`: episode URLs from the Unearthed sitemap.

## Conventions

- Windows machine; run Python with `py` (Python install manager). Python 3.12 or later.
- Python standard library only, unless a new dependency is clearly worth it. Ask first.
- Raw JSON is the source of truth. Save records as the site provides them, minus
  site-wide config (keys, analytics). Derived fields belong in a build step, never in
  the raw files.
- The search index must be rebuildable from the raw files without re-crawling.

## Crawling rules (do not relax)

- At least 15 seconds between requests to abc.net.au, plus jitter.
- Respect robots.txt; back off on 429/5xx; stop after repeated failures.
- Never use the Unearthed search service keys or other config found in page data.
- Don't run a crawl without asking: runs take a long time and hit a real site.
- The ABC's robots.txt blocks AI assistants (Claude-Web, ClaudeBot and others), so Claude
  never fetches abc.net.au itself: give the user the command and read what they save
  (e.g. `data/probe/`).

## Data handling

- Link to Unearthed for audio, artwork and full reviews; never rehost them.
- Reviewers are mostly members of the public: keep their names out of anything public.
- Exception: an artist-to-artist review link may name both artists, but never shows the
  review's text or rating, and excerpts shown elsewhere are never attributed.
