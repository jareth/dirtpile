# Dirtpile

An exploration tool for finding new music in public triple j Unearthed artist data:
local artists in a style, and networks of related artists (search only finds a starting
point).

- `readme.md`: how to set up, run, test and publish. Keep it to that.
- `project-history.md`: decisions, reasons, data findings and rejected ideas. Read the
  relevant section before a design change, and update it when a decision changes.

The site is live and public. Never crawl or upload (`deploy.py --upload`) unless the user
asks: a crawl takes hours and hits a real site, and an upload changes the public site.

## Layout

Each script's docstring explains it in full.

- `crawl.py`: finds and recrawls artists; queue in `data/state/crawl.json`. One command at
  a time. `fetch.py` is its polite fetcher, `page_data.py` reads the pages' embedded JSON,
  `history.py` keeps what each recrawl no longer shows.
- `build.py`: offline build, `data/raw/` to `data/build/`. Deterministic apart from
  time-based fields.
- `common.py`: what every script shares (paths, slugs, times, atomic saves, raw lookups).
- `report.py`: summarises the raw files into `data/report.md`.
- `site/`: the website, ES modules in `site/js/` (entry `main.js`). Write HTML only with
  `html.js`'s escaping `html` template. Mockups are in `site/design/`.
- `serve.py`: local server at http://127.0.0.1:8765/, laid out like the host.
- `deploy.py`: assembles `dist/` and uploads it. It uses `uncomment.py` (strips comments
  from the published site), `groups.py` (places and styles with their own preview page) and
  `cards.py` (share cards, cached in `data/cards/`).
- `headless.py`: browser driver for the render tests and cards. `tools/share_card.py`
  redraws `site/share.png`.
- `hosting/`: `.htaccess` and `robots.txt` for the Apache host.
- `tests/`: unit and render tests, on the invented dataset in `tests/fixtures.py`.
- `data/raw/`: `artists/`, `history/`, `homepage/`, `episodes/` and `sitemap/`. The source
  of truth; history can't be rebuilt.

## Conventions

- Windows machine; run Python with `py`. Python 3.12 or later.
- Python standard library only, unless a new dependency is clearly worth it. Ask first.
  coverage.py and ruff are dev only.
- Raw JSON is the source of truth. Save records as the site provides them, minus
  site-wide config (keys, analytics). Derived fields belong in the build step, and the
  index must be rebuildable from the raw files without re-crawling.
- Run `py tests/run.py` after every change (it also runs as a Stop hook and the pre-commit
  hook). Accept new screenshots with `py tests/render.py --update` only after checking
  `tests/render/output/report.html`.
- Any edit, even to a comment, in `site/style.css`, `site/cards/`, `site/fonts/`,
  `site/js/marks.js` or `site/js/html.js` makes the next deploy redraw and upload every
  share card (about 30 minutes and 375 MB). Don't touch them without a reason.
- The repository is meant to be public: no real artists' data, personal emails or hosting
  details in it. Use the invented artists in examples.

## Crawling rules (do not relax)

- At least 15 seconds between requests to abc.net.au, plus jitter.
- Respect robots.txt; back off on 429/5xx; stop after repeated failures.
- Never use the Unearthed search service keys or other config found in page data.
- The ABC's robots.txt blocks AI assistants (Claude-Web, ClaudeBot and others), so Claude
  never fetches abc.net.au itself: give the user the command and read what they save
  (e.g. `data/probe/`).

## Data handling

- Link to Unearthed for audio, artwork and full reviews; never rehost them.
- Reviewers are mostly members of the public: keep their names out of anything public.
- Exception: an artist-to-artist review link may name both artists, but never shows the
  review's text or rating, and excerpts shown elsewhere are never attributed.
