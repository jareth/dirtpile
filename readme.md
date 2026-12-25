# Dirtpile

Find new Australian music in public [triple j Unearthed](https://www.abc.net.au/triplejunearthed)
data: local artists in a style ("more Brisbane artists that play hyperpop"), and networks
of related artists, each with the reason they're related.

Dirtpile crawls public artist pages slowly, builds an index from them, and shows it on a
static website. It links back to Unearthed for audio, artwork and full reviews. It is an
independent project, not affiliated with the ABC or triple j.

## Requirements

- Python 3.12 or later. The scripts use only the standard library.
- Microsoft Edge or Google Chrome, for the render tests and share cards (set
  `DIRTPILE_BROWSER` to the path of another Chromium-based browser).
- To publish: `ssh` and `scp` (included with Windows), and an Apache host with SSH access.

Commands below use `py`, the Windows launcher; use `python3` elsewhere. The project is
developed on Windows.

## Set up

Clone the repository. There is nothing to install to run it. For development, add the
test tools and the pre-commit hook:

```
py -m pip install -r requirements-dev.txt
git config core.hooksPath .githooks
```

## Get the data

No data is included, as it belongs to the ABC and the artists, so you crawl your own copy
into `data/`. Read the ABC's conditions of use first, and use your own contact address:

```
py crawl.py sitemap --contact you@example.com                    # list radio episodes
py crawl.py homepage --contact you@example.com                   # newest uploads
py crawl.py episodes --max-hours 8 --contact you@example.com     # tracklists, about 7 hours
py crawl.py artists --max-hours 8 --contact you@example.com      # artist pages
py crawl.py status                                               # progress (offline)
```

- Requests are at least 15 seconds apart, so about 5,000 artists a day. Add `--limit 20`
  for a small first try.
- Stop at any time with Ctrl+C and run the same command to carry on. Run one crawl
  command at a time.
- To update later, run the same four commands. `artists` also refetches saved artists that
  look out of date.
- Please keep the delay, the robots.txt check and the back-off as they are.

`py crawl.py --help` explains every option. `py report.py` writes a summary of the data to
`data/report.md`.

## Build and run the site

```
py build.py     # index the data, offline
py serve.py     # then open http://127.0.0.1:8765/
```

Run `build.py` again after each crawl. `py build.py --show <slug>` prints one artist.

## Test

```
py tests/run.py          # the tests and lint your changes affect
py tests/run.py --all    # everything
```

The tests are offline and use invented artists. After an intended change to the site's
look, check `tests/render/output/report.html`, then accept it with
`py tests/render.py --update`.

GitHub runs everything on each pull request. If it fails, the run's `render-report`
download has the screenshots.

## Publish

To publish your own copy, first change the site's details: `SITE_URL` in `deploy.py`, the
`og:image` address in `site/index.html`, and the contact, portfolio link and terms in
`site/js/terms.js`.

```
py deploy.py                 # assemble dist/ and draw the share cards
py serve.py --dist           # look at exactly what would be uploaded
py deploy.py --upload --host user@host --dir public_html/site
```

The first run draws a share card per artist, which takes about half an hour for 8,000
artists; later runs draw only what changed. Set `DIRTPILE_SSH` and `DIRTPILE_DIR` to leave
out `--host` and `--dir`.

## Where things are

| Path | What it is |
|---|---|
| `crawl.py` | fetches pages into `data/raw/` |
| `build.py` | turns `data/raw/` into the site's files in `data/build/` |
| `site/` | the website: plain HTML, CSS and JavaScript |
| `serve.py`, `deploy.py` | run the site locally, publish it |
| `hosting/` | Apache configuration and `robots.txt` |
| `tests/` | unit and render tests |
| `data/` | everything crawled and built; not in the repository |

How the data is structured, how artists are ranked and related, and why things are the way
they are: [project-history.md](project-history.md).

## Licence

The code is under the [MIT licence](LICENSE). The fonts in `site/fonts/` have their own
(SIL Open Font License, beside them). The licence doesn't cover any data you crawl, which
belongs to the ABC and the artists.
