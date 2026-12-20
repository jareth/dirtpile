// Topsoil explorer (site/). Loads the files build.py writes (see write_site there):
//   home.json first (regions, styles, artist names), enough for the home page and start box;
//   <version>/core.json, one row per artist, in the background and before any explore view;
//   <version>/details/NN.json, one shard, when an artist page opens.
// Needs to be served over http (fetch doesn't work from file://).
"use strict";

const BUILD = "/data/build/";  // served from the site root, locally (serve.py) and live
const PAGE_SIZE = 50;  // explore list: artists shown at first, and added by each "Show more"
const UNEARTHED = "https://www.abc.net.au/triplejunearthed/artist/";
const view = document.getElementById("view");
let X = null;        // home.json
let NOW = null;
let ARTISTS = null;  // core rows as objects, in build order (related links point here)
let A = null;        // slug -> artist

// Fetch JSON, trying again after a dropped connection or a request that stalls (the
// local dev server does both; so can a bad mobile connection). timeout is per try, in ms.
async function getJSON(url, { tries = 3, timeout = 10000 } = {}) {
  for (let i = 1; ; i++) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), timeout);
    try {
      const r = await fetch(url, { signal: stop.signal });
      if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
      return await r.json();
    } catch (e) {
      if (i >= tries || /HTTP 4/.test(e.message)) throw stop.signal.aborted ? new Error(`${url}: no response`) : e;
      await new Promise(res => setTimeout(res, 300 * i));
    } finally {
      clearTimeout(timer);
    }
  }
}
// {fields, rows} (core.json, and home.json's fresh list) to artist objects.
function rowsToArtists({ fields, rows }) {
  return rows.map(row => {
    const a = {};
    fields.forEach((f, i) => a[f] = row[i]);
    a.inferred = a.inferred.map(([term, weight, via]) => ({ term, weight, via }));
    return a;
  });
}
let coreLoad = null;
function loadCore() {
  return coreLoad ||= getJSON(`${BUILD}${X.version}/core.json`, { timeout: 30000 }).then(core => {
    ARTISTS = rowsToArtists(core);
    A = new Map(ARTISTS.map(a => [a.slug, a]));
  }).catch(e => { coreLoad = null; throw e; });
}
// Detail shard for an artist: FNV-1a hash of the slug, as shard_of in build.py.
function shardOf(slug) {
  let h = 0x811c9dc5;
  for (const b of new TextEncoder().encode(slug)) h = Math.imul(h ^ b, 0x01000193) >>> 0;
  return (h % 256).toString(16).padStart(2, "0");
}
const shards = new Map();
async function loadDetails(slug) {
  const n = shardOf(slug);
  if (!shards.has(n)) {
    shards.set(n, getJSON(`${BUILD}${X.version}/details/${n}.json`).catch(e => { shards.delete(n); throw e; }));
  }
  return (await shards.get(n))[slug] || {};
}
// Related-artist reasons, [code] or [code, text]; codes as R_* in build.py.
const [R_REVIEWED, R_REVIEWED_BY, R_SAYS_LIKE, R_CITED_BY] = [0, 1, 2, 3];
const REASONS = [
  (t, me, them) => `${me} reviewed ${them}`,
  (t, me, them) => `${them} reviewed ${me}`,
  (t, me, them) => `${me} say they sound like ${them}`,
  (t, me, them) => `${them} say they sound like ${me}`,
  t => `both sound like ${t}`,
  t => `both tagged ${t}`,
  t => `same genres: ${t}`,
];
const showError = e => { view.innerHTML = `<div class="empty">Couldn't load the data: ${esc(e.message)}. Run <code>py build.py</code> and serve the project folder over http.</div>`; };

const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const daysAgo = d => d ? (NOW - new Date(d)) / 864e5 : Infinity;
function ago(d) {
  if (!d) return "never";
  const n = daysAgo(d);
  if (n < 1.5) return "today";
  if (n < 14) return `${Math.round(n)} days ago`;
  if (n < 60) return `${Math.round(n / 7)} wk ago`;
  if (n < 365) return `${Math.round(n / 30)} mo ago`;
  return `${(n / 365).toFixed(1)} yr ago`;
}
// Activity that says an artist is fresh: new uploads and reviews. Radio play isn't
// included, because stations (triple j especially) keep playing older popular tracks.
const lastActive = a => [a.latestUpload, a.lastReviewed].filter(Boolean).sort().pop();

// Freshness, about 0 to 4:
//   upload  0-2  2 for an upload today, 0.74 after two months
//   reviews 0-2  from reviewBuzz (recent reviews, each fading over ~3 weeks); about 1.7
//                for 20 reviews in the last 10 days, 1 for 5 this week
//   airplay 0-0.2  plays in the last 90 days, a tie-breaker only
function freshness(a) {
  const upload = a.latestUpload ? 2 * Math.exp(-daysAgo(a.latestUpload) / 60) : 0;
  const reviews = 2 * (1 - Math.exp(-(a.reviewBuzz || 0) / 8));
  const airplay = 0.05 * Math.log1p(a.plays90 || 0);
  return upload + reviews + airplay;
}
// Badge: a recent upload, or a run of recent reviews.
const isFresh = a => daysAgo(a.latestUpload) < 45 || (a.reviewBuzz || 0) >= 4;

// How well an artist matches the chosen style terms. Own tags and genres count fully;
// styles inferred from Sounds Like references count by their weight.
function styleMatch(a, terms, useInferred) {
  const own = new Set([...a.tags, ...a.genres.map(g => g.toLowerCase())]);
  const hits = [];
  for (const t of terms) {
    if (own.has(t)) { hits.push({ term: t, w: 1 }); continue; }
    const partial = [...own].find(o => o.includes(t) && t.length >= 4);
    if (partial) { hits.push({ term: t, w: 0.8, as: partial }); continue; }
    if (useInferred) {
      const inf = a.inferred.find(i => i.term === t || (t.length >= 4 && i.term.includes(t)));
      if (inf) { hits.push({ term: t, w: 0.5 * inf.weight + 0.2, via: inf.via }); continue; }
    }
    hits.push(null);
  }
  return hits;
}

// ---------------------------------------------------------------- routing
// Clean URLs: /explore?place=Brisbane, /artist/nuera. The host (and serve.py) answers
// every page path with index.html; links inside the site are handled here.
function parseURL() {
  const path = location.pathname, query = location.search.slice(1);
  return { parts: path.split("/").filter(Boolean), q: new URLSearchParams(query) };
}
function go(url) {
  if (url !== location.pathname + location.search) history.pushState(null, "", url);
  render();
}
addEventListener("popstate", render);
// Links inside the site change the page without a reload (new tab and modified clicks
// are left to the browser).
document.addEventListener("click", e => {
  const link = e.target.closest && e.target.closest("a[href^='/']");
  if (!link || link.target || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  go(link.getAttribute("href"));
});

// Each history entry remembers its scroll position (and how many artists a list was
// showing), so Back returns to the same spot in a long list.
const saveState = patch => history.replaceState({ ...(history.state || {}), ...patch }, "");
let scrollTimer = 0;
addEventListener("scroll", () => {
  clearTimeout(scrollTimer);
  scrollTimer = setTimeout(() => saveState({ y: scrollY }), 150);
}, { passive: true });
document.addEventListener("click", () => saveState({ y: scrollY }), true);  // before a link leaves the page

// Tab title for each page.
const setTitle = t => { document.title = t ? `${t} · Topsoil` : "Topsoil: new local music from triple j Unearthed"; };
// Screen readers: changes that don't move focus (a new result count) are read from here.
const announce = t => { const el = document.getElementById("announce"); el.textContent = ""; setTimeout(() => el.textContent = t, 50); };

let renderSeq = 0;  // a newer route wins over a render still waiting for data
let lastPage = null;  // "explore", "artist/slug" or "": a different page moves focus to its heading
async function render() {
  const seq = ++renderSeq;
  clearTimeout(scrollTimer);
  const saved = history.state || {};
  const { parts, q } = parseURL();
  // A filter change redraws the explore page: keep focus on the control that changed it.
  const focused = document.activeElement, focusId = focused && focused.id;
  const inFilters = !!(focused && focused.closest && focused.closest(".filters"));
  const page = parts[0] === "artist" ? "artist/" + parts[1] : parts[0] || "";
  window.scrollTo(0, 0);
  const artist = parts[0] === "artist" && parts[1];
  if ((artist || parts[0] === "explore") && !A) {
    view.innerHTML = `<div class="empty">Loading artists…</div>`;
    try { await loadCore(); } catch (e) { return showError(e); }
    if (seq !== renderSeq) return;
  }
  if (artist) await renderArtist(decodeSlug(parts[1]), seq);
  else if (parts[0] === "explore") renderExplore(q, saved);
  else renderHome();
  if (seq !== renderSeq) return;
  if (saved.y) window.scrollTo(0, saved.y);
  if (page !== lastPage && lastPage !== null) {
    const h1 = view.querySelector("h1");
    if (h1) { h1.tabIndex = -1; h1.focus({ preventScroll: true }); }
  } else if (page === lastPage && inFilters) {
    const el = (focusId && document.getElementById(focusId)) || view.querySelector("#f-style");
    if (el) el.focus({ preventScroll: true });
  }
  lastPage = page;
}

// ---------------------------------------------------------------- genre marks
// Stand-in for artwork: each genre is a shape, coloured from the artist's tags and laid
// out off-centre by the slug, so artists with the same genres still look different.
// Variations tried: site/design/marks.html (readme, Design).
const MARK_COLOURS = ["#7a5cff", "#ff8fc7", "#ff6a4d", "#46c1ff", "#e9e04a"];  // violet, rose, coral, sky, lemon
const GENRE_MARK = {  // genre -> shape; colours come from the artist's tags (markColours)
  Indie: "quarter", Jazz: "quarter", Roots: "quarter",
  Pop: "circle", Soul: "circle", Ambient: "circle",
  Rock: "triangle", Punk: "triangle",
  Electronic: "bars", Beats: "bars", Reggae: "bars", EDM: "bars",
  Dance: "half", "R&B": "half", Country: "half", Funk: "half",
  "Hip Hop": "square", Hardcore: "square",
  Experimental: "diamond", Metal: "diamond", Reggaeton: "diamond",
  Folk: "arc", Acoustic: "arc", Blues: "arc",
};
function hash32(s) { let h = 2166136261; for (const c of s) h = Math.imul(h ^ c.charCodeAt(0), 16777619) >>> 0; return h; }
function seeded(seed) { let x = seed || 1; return () => ((x = Math.imul(x ^ (x >>> 15), 2246822507) >>> 0, x ^= x >>> 13, x >>> 0) % 1000) / 1000; }
function markShape(kind, x, y, s, rot, fill) {
  const t = `class="s" transform="rotate(${rot} ${x + s / 2} ${y + s / 2})" fill="${fill}"`;
  switch (kind) {
    case "circle": return `<circle cx="${x + s / 2}" cy="${y + s / 2}" r="${s / 2}" ${t}/>`;
    case "half": return `<path d="M${x} ${y + s / 2}a${s / 2} ${s / 2} 0 0 1 ${s} 0z" ${t}/>`;
    case "quarter": return `<path d="M${x} ${y}h${s}a${s} ${s} 0 0 1 -${s} ${s}z" ${t}/>`;
    case "triangle": return `<path d="M${x} ${y + s}L${x + s * .55} ${y}L${x + s} ${y + s}z" ${t}/>`;
    case "square": return `<rect x="${x}" y="${y}" width="${s * .8}" height="${s * .8}" ${t}/>`;
    case "diamond": return `<path d="M${x + s / 2} ${y}L${x + s} ${y + s / 2}L${x + s / 2} ${y + s}L${x} ${y + s / 2}z" ${t}/>`;
    case "arc": return `<path d="M${x} ${y + s}a${s} ${s} 0 0 1 ${s} -${s}v${s * .28}a${s * .72} ${s * .72} 0 0 0 -${s * .72} ${s * .72}z" ${t}/>`;
    case "bars": return `<g ${t}>${[0, 1, 2].map(i => `<rect x="${x + i * s * .36}" y="${y}" width="${s * .2}" height="${s}"/>`).join("")}</g>`;
  }
}
const r1 = n => Math.round(n * 10) / 10;
// Colours: one per genre shape, each from one of the artist's own tags (rarest first, as
// build.py sorts them), so artists with the same genres still differ. No two shapes share
// a colour. Artists without tags fall back to their slug.
function markColours(a) {
  const tags = a.tags.filter(t => !a.genres.some(g => g.toLowerCase() === t));
  const used = new Set(), out = [];
  for (let i = 0; i < Math.max(1, a.genres.length); i++) {
    let c = hash32(tags[i] || tags[0] || a.slug + i) % MARK_COLOURS.length;
    while (used.has(c)) c = (c + 1) % MARK_COLOURS.length;
    used.add(c);
    out.push(MARK_COLOURS[c]);
  }
  return out;
}
// a: an artist (slug, genres, tags). Shapes by genre, colours by tag, layout by slug.
function genreMark(a, size = 52) {
  const rand = seeded(hash32(a.slug)), colours = markColours(a);
  const parts = (a.genres.length ? a.genres : [""]).map((g, i) => {
    const kind = GENRE_MARK[g] || "circle";
    const s = 46 + rand() * 26, x = 4 + rand() * (96 - s), y = 4 + rand() * (96 - s);
    return markShape(kind, r1(x), r1(y), r1(s), [0, 90, 180, 270][Math.floor(rand() * 4)], GENRE_MARK[g] ? colours[i] : "var(--ink3)");
  }).join("");
  return `<svg class="mark" width="${size}" height="${size}" viewBox="0 0 100 100" aria-hidden="true"><rect class="bg" width="100" height="100"/>${parts}</svg>`;
}

// A path segment as text, or "" if its %-escapes aren't valid UTF-8 (/artist/%E0 once
// threw here and left the page on "Loading artists…").
function decodeSlug(part) {
  try { return decodeURIComponent(part); } catch (e) { return ""; }
}

// A linked-only artist's name, or undefined. stubs is a plain object, so only its own
// keys count: X.stubs["constructor"] is Object's constructor function.
function stubName(slug) {
  return Object.hasOwn(X.stubs, slug) ? X.stubs[slug] : undefined;
}

// ---------------------------------------------------------------- trail
// Whatever is stored, the trail is a list of strings: a bad value once stopped the app.
const trail = (() => {
  try {
    const t = JSON.parse(sessionStorage.getItem("trail") || "[]");
    return Array.isArray(t) ? t.filter(s => typeof s === "string").slice(-8) : [];
  } catch (e) { return []; }
})();
function pushTrail(slug) {
  const i = trail.indexOf(slug);
  if (i >= 0) trail.splice(i, 1);
  trail.push(slug);
  if (trail.length > 8) trail.shift();
  try { sessionStorage.setItem("trail", JSON.stringify(trail)); } catch (e) { /* ignore */ }
}

// ---------------------------------------------------------------- home
// place= in an explore link: a state code (QLD) or a region name (Brisbane).
const placeLink = place => `/explore?place=${encodeURIComponent(place)}`;
const STATE_NAMES = { ACT: "Australian Capital Territory", NSW: "New South Wales", NT: "Northern Territory",
  QLD: "Queensland", SA: "South Australia", TAS: "Tasmania", VIC: "Victoria", WA: "Western Australia" };
let openState = "";  // the state whose regions are showing on the home page

function renderHome() {
  setTitle("");
  const fresh = rowsToArtists(X.fresh);
  const states = Object.entries(X.states).sort((a, b) => b[1] - a[1]);
  const regionsOf = st => X.regions.filter(r => r.state === st).sort((a, b) => b.artists - a.artists);
  const styles = X.styles.filter(s => s.artists >= 4).slice(0, 60);
  view.innerHTML = `
    <div class="head"><h1>Find new <span class="soft">local</span> music</h1>
      <p>${X.counts.artists.toLocaleString()} artists from triple j Unearthed, by region and style</p></div>
    <p class="intro">Start from somewhere near you or a style you like, then follow related artists.
      Or search above for an artist you already know.</p>
    <h2>Fresh right now</h2>
    <div class="results fresh-list">${fresh.map(a => card(a)).join("")}</div>
    <p class="more"><a href="/explore">See all ${X.counts.artists.toLocaleString()} artists, freshest first</a></p>
    <h2>Local artists</h2>
    <div class="states">${states.map(([st, n]) => {
      const many = regionsOf(st).length > 1;
      return `<div class="state st-${esc(st)}${many ? "" : " solo"}">
        <a href="${placeLink(st)}" title="${esc(STATE_NAMES[st] || st)}"><b>${esc(st)}</b><span class="n">${n.toLocaleString()}</span></a>
        ${many ? `<button type="button" data-state="${esc(st)}" aria-expanded="false" aria-controls="state-regions"
          aria-label="Regions in ${esc(STATE_NAMES[st] || st)}"><i aria-hidden="true"></i></button>` : ""}
      </div>`;
    }).join("")}</div>
    <div id="state-regions" class="home-grid" hidden></div>
    <h2>Styles</h2>
    <div>${styles.map(s => `<a class="chip" href="/explore?style=${encodeURIComponent(s.term)}">${esc(s.term)} <span class="n">${s.artists}</span></a>`).join("")}</div>`;

  const panel = view.querySelector("#state-regions");
  const show = st => {
    openState = st;
    view.querySelectorAll(".state button").forEach(b => {
      const on = b.dataset.state === st;
      b.setAttribute("aria-expanded", on);
      b.parentElement.classList.toggle("open", on);
    });
    panel.hidden = !st;
    panel.className = `home-grid st-${st}`;
    panel.innerHTML = st ? regionsOf(st).map(r =>
      `<a href="${placeLink(r.region)}"><span>${esc(r.region)}</span><span class="n">${r.artists}</span></a>`).join("") : "";
  };
  view.querySelectorAll(".state button").forEach(b => b.onclick = () => show(openState === b.dataset.state ? "" : b.dataset.state));
  if (openState) show(openState);  // still open after going back to the home page
}

// ---------------------------------------------------------------- explore
let moreOpen = false;  // "More filters" stays open while filters change

function renderExplore(q, saved = {}) {
  const place = q.get("place") || "";  // a state code or a region name
  const state = STATE_NAMES[place] ? place : "";
  const region = state ? "" : place;
  const terms = (q.get("style") || "").split(",").map(s => s.trim().toLowerCase()).filter(Boolean);
  const mode = q.get("mode") || "all";
  const useInferred = q.get("inferred") !== "0";
  const recent = q.get("recent") || "";

  const set = (k, v) => {
    const n = new URLSearchParams(q);
    v ? n.set(k, v) : n.delete(k);
    go("/explore?" + n.toString());
  };

  let rows = [];
  for (const a of ARTISTS) {
    if (state && a.state !== state) continue;
    if (region && a.region !== region) continue;
    if (recent && daysAgo(lastActive(a)) > +recent) continue;
    let match = 0, hits = [];
    if (terms.length) {
      hits = styleMatch(a, terms, useInferred);
      const found = hits.filter(Boolean);
      if (mode === "all" ? found.length < terms.length : !found.length) continue;
      match = found.reduce((s, h) => s + h.w, 0) / terms.length;
    }
    rows.push({ a, match, hits, fresh: freshness(a) });
  }
  const sorters = {
    fresh: (x, y) => (y.match * 2 + y.fresh) - (x.match * 2 + x.fresh),
    upload: (x, y) => (y.a.latestUpload || "").localeCompare(x.a.latestUpload || ""),
    played: (x, y) => (y.a.lastPlayed || "").localeCompare(x.a.lastPlayed || ""),
    plays: (x, y) => y.a.plays - x.a.plays,
    reviews: (x, y) => y.a.reviews - x.a.reviews,
  };
  // Only known sort names: the value from the URL ends up in a link below.
  const sort = Object.hasOwn(sorters, q.get("sort")) ? q.get("sort") : "fresh";
  rows.sort(sorters[sort]);

  // A list filtered to a state or region takes the state's colour (style.css, State colours).
  // Some regions sit in two states (Canberra: ACT and NSW); the first listed wins.
  const headState = state || (region && (X.regions.find(r => r.region === region) || {}).state) || "";
  // Title words are escaped; the joining words ("in", "+", "or") are set in a softer shade.
  const soft = w => ` <span class="soft">${w}</span> `;
  const styleTitle = terms.map(esc).join(soft(mode === "all" ? "+" : "or"));
  const placeTitle = esc(region || STATE_NAMES[state] || "");
  const title = styleTitle && placeTitle ? styleTitle + soft("in") + placeTitle : styleTitle || placeTitle || "All artists";

  const stateOrder = Object.entries(X.states).sort((a, b) => b[1] - a[1]).map(([st]) => st);
  const placeOptions = `<option value="">Anywhere</option>` + stateOrder.map(st =>
    `<optgroup label="${esc(STATE_NAMES[st] || st)}"><option value="${esc(st)}" ${state === st ? "selected" : ""}>All of ${esc(STATE_NAMES[st] || st)}</option>${
      X.regions.filter(r => r.state === st).sort((a, b) => b.artists - a.artists).map(r =>
        `<option value="${esc(r.region)}" ${region === r.region && headState === st ? "selected" : ""}>${esc(r.region)}${r.aliases.length ? " / " + esc(r.aliases[0]) : ""}</option>`).join("")
    }</optgroup>`).join("");
  setTitle([terms.join(mode === "all" ? " + " : " or "), region || STATE_NAMES[state] || ""].filter(Boolean).join(" in ") || "All artists");
  announce(`${rows.length.toLocaleString()} artist${rows.length === 1 ? "" : "s"}`);
  const sorts = [["fresh", terms.length ? "best match, freshest first" : "freshest first"], ["upload", "newest upload first"],
    ["played", "recently played first"], ["plays", "most played first"], ["reviews", "most reviewed first"]];
  const recents = [["90", "3 months"], ["180", "6 months"], ["365", "a year"]];
  // Filters set behind "More filters" show as chips, so nothing set is ever out of sight.
  const extras = [
    mode === "any" && ["mode", "matching any style"],
    recent && ["recent", `active within ${(recents.find(([v]) => v === recent) || [, recent + " days"])[1]}`],
    !useInferred && ["inferred", "own tags only"],
  ].filter(Boolean);
  const shown = Math.min(rows.length, Math.max(PAGE_SIZE, saved.shown || 0));

  view.innerHTML = `
    <div class="head${headState ? " st-" + esc(headState) : ""}"><h1>${title}</h1>
      <p>${rows.length.toLocaleString()} artist${rows.length === 1 ? "" : "s"},
        <select id="f-sort" aria-label="Sort">${sorts.map(([v, l]) => `<option value="${v}" ${v === sort ? "selected" : ""}>${l}</option>`).join("")}</select></p></div>
    <div class="filters">
      <div class="bar">
        <label class="place">Place<select id="f-place">${placeOptions}</select></label>
        <div class="styles"><label for="f-style">Styles</label>
          <div class="row">${terms.map(t => `<span class="chip genre">${esc(t)}<button data-rm="${esc(t)}" aria-label="Remove ${esc(t)}">×</button></span>`).join("")}
            <span class="add"><input id="f-style" autocomplete="off" placeholder="add a style…" role="combobox" aria-expanded="false" aria-controls="f-suggest">
            <ul id="f-suggest" role="listbox" hidden></ul></span></div></div>
        <button type="button" class="more-toggle" aria-expanded="${moreOpen}" aria-controls="more">More filters<i aria-hidden="true"></i></button>
      </div>
      <div id="more" ${moreOpen ? "" : "hidden"}>
        <label>Match<select id="f-mode"><option value="all" ${mode === "all" ? "selected" : ""}>all styles</option><option value="any" ${mode === "any" ? "selected" : ""}>any style</option></select></label>
        <label>Active within<select id="f-recent"><option value="">any time</option>${recents.map(([v, l]) => `<option value="${v}" ${v === recent ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <label class="check"><input type="checkbox" id="f-inferred" ${useInferred ? "checked" : ""}> include artists whose Sounds Like suggests the style</label>
      </div>
      ${extras.length || place || terms.length ? `<div class="set">${extras.map(([k, l]) =>
        `<span class="chip">${esc(l)}<button data-clear="${k}" aria-label="Remove: ${esc(l)}">×</button></span>`).join("")}
        <a class="clear" href="${esc("/explore" + (sort !== "fresh" ? "?" + new URLSearchParams({ sort }) : ""))}">Clear all</a></div>` : ""}
    </div>
    <div class="results">${rows.slice(0, shown).map(r => card(r.a, whyStyles(r.hits))).join("") || `<div class="empty">No artists match. Try "any style" (More filters), fewer styles, or a wider area.</div>`}</div>
    ${rows.length > shown ? `<div class="more-results"><span id="shown"></span><button type="button" class="button ghost" id="show-more"></button></div>` : ""}`;

  view.querySelector("#f-place").onchange = e => set("place", e.target.value);
  view.querySelector("#f-sort").onchange = e => set("sort", e.target.value === "fresh" ? "" : e.target.value);
  view.querySelector("#f-mode").onchange = e => set("mode", e.target.value === "all" ? "" : e.target.value);
  view.querySelector("#f-recent").onchange = e => set("recent", e.target.value);
  view.querySelector("#f-inferred").onchange = e => set("inferred", e.target.checked ? "" : "0");
  view.querySelectorAll("[data-rm]").forEach(b => b.onclick = () => set("style", terms.filter(t => t !== b.dataset.rm).join(",")));
  view.querySelectorAll("[data-clear]").forEach(b => b.onclick = () => set(b.dataset.clear, ""));
  const toggle = view.querySelector(".more-toggle"), more = view.querySelector("#more");
  toggle.onclick = () => {
    moreOpen = !moreOpen;
    toggle.setAttribute("aria-expanded", moreOpen);
    more.hidden = !moreOpen;
  };
  styleSuggest(view.querySelector("#f-style"), view.querySelector("#f-suggest"), terms,
    t => set("style", [...terms, t].join(",")));

  // Show more: add the next PAGE_SIZE artists in place, and remember how many for Back.
  const moreBtn = view.querySelector("#show-more");
  if (moreBtn) {
    let n = shown;
    const results = view.querySelector(".results"), note = view.querySelector("#shown");
    const label = () => {
      note.textContent = `Showing ${n.toLocaleString()} of ${rows.length.toLocaleString()}`;
      moreBtn.textContent = `Show ${Math.min(PAGE_SIZE, rows.length - n)} more`;
    };
    label();
    moreBtn.onclick = () => {
      results.insertAdjacentHTML("beforeend", rows.slice(n, n + PAGE_SIZE).map(r => card(r.a, whyStyles(r.hits))).join(""));
      n = Math.min(rows.length, n + PAGE_SIZE);
      saveState({ shown: n });
      if (n >= rows.length) moreBtn.parentElement.remove(); else label();
    };
  }
}

// Suggestions for the "add a style" box: styles in home.json, best match first, then the
// most used. Enter adds the highlighted one, or the typed text if nothing matches.
function styleSuggest(input, list, chosen, add) {
  let opts = [], on = 0;
  const close = () => { list.hidden = true; input.setAttribute("aria-expanded", "false"); };
  const draw = () => {
    list.innerHTML = opts.map((s, i) => `<li id="style-opt-${i}" role="option" data-i="${i}" class="${i === on ? "on" : ""}" aria-selected="${i === on}"><span>${esc(s.term)}</span><span class="kind">${s.artists}</span></li>`).join("");
    list.hidden = !opts.length;
    input.setAttribute("aria-expanded", String(!!opts.length));
    input.setAttribute("aria-activedescendant", opts.length ? `style-opt-${on}` : "");
  };
  input.addEventListener("input", () => {
    const v = fold(input.value.trim());
    if (!v) { opts = []; return close(); }
    const rank = s => { const k = fold(s.term); return k.startsWith(v) ? 0 : k.includes(" " + v) ? 1 : k.includes(v) ? 2 : 9; };
    opts = X.styles.filter(s => !chosen.includes(s.term)).map(s => [rank(s), s]).filter(([r]) => r < 9)
      .sort((a, b) => a[0] - b[0] || b[1].artists - a[1].artists).slice(0, 8).map(([, s]) => s);
    on = 0;
    draw();
  });
  input.addEventListener("keydown", e => {
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && opts.length && !list.hidden) {
      e.preventDefault();
      on = (on + (e.key === "ArrowDown" ? 1 : opts.length - 1)) % opts.length;
      draw();
    } else if (e.key === "Enter") {
      e.preventDefault();
      const t = !list.hidden && opts[on] ? opts[on].term : input.value.trim().toLowerCase();
      if (t && !chosen.includes(t)) add(t);
    } else if (e.key === "Escape") close();
  });
  list.addEventListener("mousedown", e => { const li = e.target.closest("li"); if (li) { e.preventDefault(); add(opts[+li.dataset.i].term); } });
  input.addEventListener("blur", () => setTimeout(close, 150));
}

function whyStyles(hits) {
  return hits.filter(Boolean).map(h =>
    h.via ? `sounds like <b>${esc(h.via)}</b>, cited by ${esc(h.term)} artists`
    : h.as ? `tagged <b>${esc(h.as)}</b>` : "").filter(Boolean).join(" · ");
}

// An artist tile. Activity lines stack on the right when wide and run as one line when
// narrow (style.css, .item .act), so each ends with a hidden separator and a <br>.
function card(a, why) {
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const act = [
    a.latestUpload ? `uploaded <b>${ago(a.latestUpload)}</b>` : "",
    a.reviews30 ? `<b class="${a.reviewBuzz >= 4 ? "hot" : ""}">${a.reviews30}</b> review${a.reviews30 === 1 ? "" : "s"} in 30 days, ${a.reviews} total`
      : a.reviews ? plural(a.reviews, "review") : "",
    a.plays ? `${plural(a.plays, "play")}, last ${ago(a.lastPlayed)}` : "",
  ].filter(Boolean).join(`<span class="sep"> · </span><br>`);
  const tags = a.tags.filter(t => !a.genres.some(g => g.toLowerCase() === t)).slice(0, 4);
  // The cut corner takes the colour of the mark's first shape.
  return `<div class="item" style="--c:${a.genres.some(g => GENRE_MARK[g]) ? markColours(a)[0] : "var(--ink3)"}">${genreMark(a)}
    <div><a class="name" href="/artist/${encodeURIComponent(a.slug)}">${esc(a.name)}</a>${isFresh(a) ? `<span class="fresh">fresh</span>` : ""}</div>
    <div class="place">${a.region ? `<b>${esc(a.region)}</b><span class="st">, ${esc(a.state)}</span>` : ""}${a.region && a.genres.length ? " · " : ""}${a.genres.map(esc).join(" / ")}</div>
    <div class="tags">${tags.map(t => `<span>${esc(t)}</span>`).join("")}</div>
    <div class="act">${act}</div>
    ${why ? `<div class="why">${why}</div>` : ""}
  </div>`;
}

// ---------------------------------------------------------------- artist
async function renderArtist(slug, seq) {
  const a = A.get(slug);
  if (!a) {
    const s = stubName(slug);
    setTitle(s || "Unknown artist");
    view.innerHTML = `<div class="empty">${s ? `${esc(s)} hasn't been crawled yet. <a href="${esc(UNEARTHED + slug)}" target="_blank" rel="noopener">Open on Unearthed</a>` : "Unknown artist."}</div>`;
    return;
  }
  let d;
  try { d = await loadDetails(slug); } catch (e) { return showError(e); }
  if (seq !== renderSeq) return;
  pushTrail(slug);
  setTitle(a.name);
  const crumbs = trail.slice(0, -1).filter(s => A.has(s)).map(s => `<a href="/artist/${encodeURIComponent(s)}">${esc(A.get(s).name)}</a>`);
  const topTags = a.tags.slice(0, 3);
  const localLike = `${placeLink(a.region || "")}&mode=any&style=${encodeURIComponent((topTags.length ? topTags : a.genres.map(g => g.toLowerCase())).join(","))}`;
  // build.py keeps only http(s) links; checked again here because they become hrefs.
  const links = Object.entries(d.links || {}).filter(([, v]) => /^https?:\/\//i.test(v))
    .map(([k, v]) => `<a href="${esc(v)}" target="_blank" rel="noopener">${esc(k)}</a>`).join(" · ");
  const styleLink = t => `<a class="chip" href="/explore?style=${encodeURIComponent(t)}">${esc(t)}</a>`;
  // Related artists, with the groups the filter above the list can narrow to.
  const related = (d.related || []).map(r => relatedCard(r, a));
  const groups = [["connected", "Connected"], ["local", `In ${a.region || ""}`]]
    .map(([g, label]) => [g, label, related.filter(r => r.groups.includes(g)).length])
    .filter(([g, , n]) => n && n < related.length && (g !== "local" || a.region));

  view.innerHTML = `
    ${crumbs.length ? `<div class="trail">Your path: ${crumbs.join(" → ")} → <b>${esc(a.name)}</b></div>` : ""}
    <div class="head artist-head${a.state ? " st-" + esc(a.state) : ""}">${genreMark(a, 96)}<h1>${esc(a.name)}</h1>
      <p>${a.region ? `<a href="${placeLink(a.region)}">${esc(a.region)}</a>, ${esc(a.state)}` : ""}${a.region && a.genres.length ? " · " : ""}${a.genres.map(esc).join(" / ")}</p></div>
    ${d.summary ? `<p class="summary">${esc(d.summary)}</p>` : ""}
    <p><a class="button" href="${esc(UNEARTHED + a.slug)}" target="_blank" rel="noopener">Listen on Unearthed</a>
       <a class="button ghost" href="${localLike}">More like this in ${esc(a.region || "their region")}</a></p>
    <div class="facts">
      <div><b>${a.latestUpload ? ago(a.latestUpload) : "unknown"}</b>latest upload</div>
      <div><b>${a.plays} radio play${a.plays === 1 ? "" : "s"}</b>${a.lastPlayed ? `last ${ago(a.lastPlayed)}` : "not played yet"}</div>
      <div><b>${a.reviews} review${a.reviews === 1 ? "" : "s"}</b>${a.lastReviewed ? `last ${ago(a.lastReviewed)}` : "none yet"}</div>
    </div>
    <div class="two artist-info">
      <div>
        <h2>Style</h2>
        <div>${a.genres.map(g => `<a class="chip genre" href="/explore?style=${encodeURIComponent(g.toLowerCase())}">${esc(g)}</a>`).join("")}${a.tags.map(styleLink).join("")}</div>
        ${a.inferred.length ? `<div class="derived">${a.inferred.slice(0, 6).map(i => `<a class="chip inferred" href="/explore?style=${encodeURIComponent(i.term)}" title="via ${esc(i.via)}">${esc(i.term)}</a>`).join("")}<button type="button" class="info" aria-expanded="false" aria-controls="derived-info" aria-label="How the dashed styles are worked out">i</button></div>
        <div id="derived-info" class="info-panel" hidden>
          <p>The dashed styles come from who the artist says they sound like. Other Unearthed artists name the same acts in their Sounds Like, and tag themselves with styles. When enough of the artists naming an act share a style, that style is suggested for everyone who names it.</p>
          <p>For example, if most artists who say they sound like Daft Punk tag themselves house, an artist who also names Daft Punk is suggested house. A style needs at least two other artists behind it, and styles the artist already uses aren't repeated. On a computer, hover over a dashed style to see the act it came from.</p>
        </div>` : ""}
      </div>
      <div>
        <h2>Sounds like</h2>
        <p class="soundslike">${(d.soundsLike || []).map(esc).join(", ") || `<span class="muted">not given</span>`}</p>
        ${links ? `<p class="links">${links}</p>` : ""}
      </div>
    </div>
    <div class="rel-head"><h2>Related artists</h2>
      ${groups.length ? `<div class="rel-filter" role="group" aria-label="Show related artists">
        <button type="button" data-g="" aria-pressed="true">All ${related.length}</button>${groups.map(([g, label, n]) =>
        `<button type="button" data-g="${g}" aria-pressed="false">${esc(label)} ${n}</button>`).join("")}</div>` : ""}</div>
    <div class="results related">${related.map(r => r.html).join("") || `<div class="empty">No related artists yet.</div>`}</div>`;

  const info = view.querySelector(".info");
  if (info) info.onclick = () => {
    const open = info.getAttribute("aria-expanded") !== "true";
    info.setAttribute("aria-expanded", open);
    view.querySelector("#derived-info").hidden = !open;
  };
  view.querySelectorAll(".rel-filter button").forEach(b => b.onclick = () => {
    view.querySelectorAll(".rel-filter button").forEach(x => x.setAttribute("aria-pressed", x === b));
    view.querySelectorAll(".related .item").forEach(t => t.hidden = !!b.dataset.g && !t.dataset.groups.split(" ").includes(b.dataset.g));
  });
}

// Connected: they reviewed each other, or one names the other in Sounds Like.
const CONNECTED = new Set([R_REVIEWED, R_REVIEWED_BY, R_SAYS_LIKE, R_CITED_BY]);

// r = [core row or linked-only slug, score x 100, ...reasons]
// Returns {html, groups}: groups are the related-list filters it belongs to.
function relatedCard(r, me) {
  const [target, , ...reasons] = r;
  const other = typeof target === "number" ? ARTISTS[target] : null;
  const name = other ? other.name : stubName(target) || target;
  const why = reasons.map(([code, t]) => esc(REASONS[code](t, me.name, name))).join(" · ");
  const groups = [reasons.some(([code]) => CONNECTED.has(code)) && "connected",
    other && me.region && other.region === me.region && "local"].filter(Boolean);
  const tag = html => ({ groups, html: html.replace('<div class="item"', `<div class="item" data-groups="${groups.join(" ")}"`) });
  if (other) return tag(card(other, why));
  return tag(`<div class="item">${genreMark({ slug: String(target), genres: [], tags: [] })}
    <div><a class="name" href="${esc(UNEARTHED + target)}" target="_blank" rel="noopener">${esc(name)}</a></div>
    <div class="place">not in Topsoil yet; opens Unearthed</div><div class="tags"></div><div class="act"></div>
    <div class="why">${why}</div></div>`);
}

// ---------------------------------------------------------------- start box
const startBox = document.getElementById("start");
const suggest = document.getElementById("suggest");
const fold = s => s.toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "");
let entries = [];
function buildEntries() {
  entries = [
    ...X.names.map(([slug, name, region]) => ({ kind: "artist", label: name, sub: region || "", key: fold(name), hash: `/artist/${encodeURIComponent(slug)}` })),
    ...X.regions.flatMap(r => [r.region, ...r.aliases].map(n => ({ kind: "region", label: n, sub: n === r.region ? r.state : `${r.region}, ${r.state}`, key: fold(n), hash: placeLink(r.region) }))),
    ...X.styles.map(s => ({ kind: "style", label: s.term, sub: `${s.artists} artists`, key: fold(s.term), hash: `/explore?style=${encodeURIComponent(s.term)}` })),
  ];
}
let shown = [], active = 0;
function showSuggest() {
  const q = fold(startBox.value.trim());
  if (!q) { suggest.hidden = true; return; }
  const rank = e => e.key.startsWith(q) ? 0 : e.key.includes(" " + q) ? 1 : e.key.includes(q) ? 2 : 9;
  shown = entries.map(e => [rank(e), e]).filter(([r]) => r < 9)
    .sort((a, b) => a[0] - b[0] || a[1].key.length - b[1].key.length).slice(0, 12).map(([, e]) => e);
  active = 0;
  suggest.innerHTML = shown.map((e, i) => `<li id="start-opt-${i}" role="option" aria-selected="${!i}" data-i="${i}" class="${i ? "" : "on"}"><span>${esc(e.label)} <span class="kind">${esc(e.sub)}</span></span><span class="kind">${e.kind}</span></li>`).join("");
  suggest.hidden = !shown.length;
  startBox.setAttribute("aria-expanded", String(!!shown.length));
  startBox.setAttribute("aria-activedescendant", shown.length ? "start-opt-0" : "");
}
function pick(i) {
  const e = shown[i];
  if (!e) return;
  startBox.value = "";
  suggest.hidden = true;
  go(e.hash);
}
startBox.addEventListener("input", showSuggest);
startBox.addEventListener("keydown", e => {
  if (suggest.hidden) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    active = (active + (e.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length;
    suggest.querySelectorAll("li").forEach((li, i) => { li.classList.toggle("on", i === active); li.setAttribute("aria-selected", i === active); });
    startBox.setAttribute("aria-activedescendant", `start-opt-${active}`);
  } else if (e.key === "Enter") { e.preventDefault(); pick(active); }
  else if (e.key === "Escape") { suggest.hidden = true; startBox.setAttribute("aria-expanded", "false"); }
});
suggest.addEventListener("mousedown", e => { const li = e.target.closest("li"); if (li) pick(+li.dataset.i); });
startBox.addEventListener("blur", () => setTimeout(() => suggest.hidden = true, 150));

(async function start() {
  try { X = await getJSON(`${BUILD}home.json`); } catch (e) { return showError(e); }
  NOW = new Date(X.builtAt);
  X.styles = X.styles.map(([term, artists]) => ({ term, artists }));
  buildEntries();
  document.getElementById("foot").textContent =
    `Topsoil is an independent project, not affiliated with the ABC or triple j. ` +
    `${X.counts.artists.toLocaleString()} artists from public triple j Unearthed pages, airplay from ` +
    `${X.counts.episodes.toLocaleString()} episodes since ${X.airplayFrom}, updated ${X.builtAt.slice(0, 10)}. ` +
    `Listen, see artwork and read reviews on Unearthed.`;
  render();
  loadCore().catch(() => {});  // in the background, so explore views open without a wait
})();
