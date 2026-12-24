// The explore list: artists filtered by place, styles and activity, sorted, 50 at a time.
import { site } from "./data.js";
import { card, whyStyles } from "./cards.js";
import { bestMatches, combobox, fold } from "./combobox.js";
import { addHTML, html, join, setHTML } from "./html.js";
import { daysAgo, freshness, lastActive, STATE_NAMES, styleMatch } from "./model.js";
import { announce, go, saveState, setTitle, view } from "./router.js";

const PAGE_SIZE = 50;  // artists shown at first, and added by each "Show more"
let moreOpen = false;  // "More filters" stays open while filters change
let sortInfoOpen = false;  // so does the explanation of the sorts

const sorters = {
  fresh: (x, y) => (y.match * 2 + y.fresh) - (x.match * 2 + x.fresh),
  upload: (x, y) => (y.a.latestUpload || "").localeCompare(x.a.latestUpload || ""),
  played: (x, y) => (y.a.lastPlayed || "").localeCompare(x.a.lastPlayed || ""),
  plays: (x, y) => y.a.plays - x.a.plays,
  reviews: (x, y) => (y.a.lastReviewed || "").localeCompare(x.a.lastReviewed || ""),
};
const RECENTS = [["90", "3 months"], ["180", "6 months"], ["365", "a year"]];

export function renderExplore(q, saved = {}) {
  const home = site.home;
  const place = q.get("place") || "";  // a state code or a region name
  const state = STATE_NAMES[place] ? place : "";
  const region = state ? "" : place;
  const terms = (q.get("style") || "").split(",").map(s => s.trim().toLowerCase()).filter(Boolean);
  const mode = q.get("mode") || "all";
  const useInferred = q.get("inferred") !== "0";
  const recent = q.get("recent") || "";
  // Only known sort names: the value from the URL ends up in a link below.
  const sort = Object.hasOwn(sorters, q.get("sort")) ? q.get("sort") : "fresh";

  const set = (k, v) => {
    const n = new URLSearchParams(q);
    v ? n.set(k, v) : n.delete(k);
    go("/explore?" + n.toString());
  };

  const rows = [];
  for (const a of site.artists) {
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
  rows.sort(sorters[sort]);
  const cards = list => list.map(r => card(r.a, whyStyles(r.hits)));

  // A list filtered to a state or region takes the state's colour (style.css, State colours).
  // Some regions sit in two states (Canberra: ACT and NSW); the first listed wins.
  const headState = state || (region && (home.regions.find(r => r.region === region) || {}).state) || "";
  // The joining words ("in", "+", "or") are set in a softer shade.
  const soft = w => html` <span class="soft">${w}</span> `;
  const placeName = region || STATE_NAMES[state] || "";
  const styleTitle = join(terms, soft(mode === "all" ? "+" : "or"));
  const title = terms.length && placeName ? html`${styleTitle}${soft("in")}${placeName}`
    : terms.length ? styleTitle : placeName || "All artists";
  setTitle([terms.join(mode === "all" ? " + " : " or "), placeName].filter(Boolean).join(" in ") || "All artists");
  announce(`${rows.length.toLocaleString()} artist${rows.length === 1 ? "" : "s"}`);

  const stateOrder = Object.entries(home.states).sort((a, b) => b[1] - a[1]).map(([st]) => st);
  const placeOptions = stateOrder.map(st => html`<optgroup label="${STATE_NAMES[st] || st}"><option value="${st}" ${state === st ? "selected" : ""}>All of ${STATE_NAMES[st] || st}</option>${
    home.regions.filter(r => r.state === st).sort((a, b) => b.artists - a.artists).map(r =>
      html`<option value="${r.region}" ${region === r.region && headState === st ? "selected" : ""}>${r.region}${r.aliases.length ? " / " + r.aliases[0] : ""}</option>`)
  }</optgroup>`);
  const sorts = [["fresh", terms.length ? "best match, freshest first" : "freshest first"], ["upload", "newest upload first"],
    ["played", "recently played first"], ["plays", "most played first"], ["reviews", "recently reviewed first"]];
  const option = (v, label, on) => html`<option value="${v}" ${on ? "selected" : ""}>${label}</option>`;
  // Filters set behind "More filters" show as chips, so nothing set is ever out of sight.
  const extras = [
    mode === "any" && ["mode", "matching any style"],
    recent && ["recent", `active within ${(RECENTS.find(([v]) => v === recent) || [, recent + " days"])[1]}`],
    !useInferred && ["inferred", "own tags only"],
  ].filter(Boolean);
  const shown = Math.min(rows.length, Math.max(PAGE_SIZE, saved.shown || 0));

  setHTML(view, html`
    <div class="head${headState ? " st-" + headState : ""}"><h1>${title}</h1>
      <p>${rows.length.toLocaleString()} artist${rows.length === 1 ? "" : "s"},
        <select id="f-sort" aria-label="Sort">${sorts.map(([v, l]) => option(v, l, v === sort))}</select>
        <button type="button" class="info" aria-expanded="${sortInfoOpen}" aria-controls="sort-info" aria-label="How the artists are ordered">i</button></p></div>
    <div id="sort-info" class="info-panel sort-info" ${sortInfoOpen ? "" : "hidden"}>
      <p><b>Freshest first</b> puts artists with recent activity at the top. A new upload counts most and
        fades over about two months. A run of recent reviews counts almost as much and fades over about three
        weeks, so an artist can be fresh without a new track. Recent radio play only breaks ties, because
        stations keep playing older favourites. Lifetime plays and review totals don't count.</p>
      <p>With styles chosen, how well an artist matches them counts double. An artist's own genres and tags
        match fully; styles suggested by the artists they say they sound like count for less.</p>
      <p>The <span class="fresh">fresh</span> label means an upload in the last 45 days or several reviews in
        the last few weeks. The other sorts each order by one thing: latest upload, last radio play, total
        plays or latest review. Activity is counted up to the last update, ${home.builtAt.slice(0, 10)}.</p>
    </div>
    <div class="filters">
      <div class="bar">
        <label class="place">Place<select id="f-place"><option value="">Anywhere</option>${placeOptions}</select></label>
        <div class="styles"><label for="f-style">Styles</label>
          <div class="row">${terms.map(t => html`<span class="chip genre">${t}<button data-rm="${t}" aria-label="Remove ${t}">×</button></span>`)}
            <span class="add"><input id="f-style" autocomplete="off" placeholder="add a style…" role="combobox" aria-expanded="false" aria-controls="f-suggest">
            <ul id="f-suggest" role="listbox" hidden></ul></span></div></div>
        <button type="button" class="more-toggle" aria-expanded="${moreOpen}" aria-controls="more">More filters<i aria-hidden="true"></i></button>
      </div>
      <div id="more" ${moreOpen ? "" : "hidden"}>
        <label>Match<select id="f-mode">${option("all", "all styles", mode === "all")}${option("any", "any style", mode === "any")}</select></label>
        <label>Active within<select id="f-recent"><option value="">any time</option>${RECENTS.map(([v, l]) => option(v, l, v === recent))}</select></label>
        <label class="check"><input type="checkbox" id="f-inferred" ${useInferred ? "checked" : ""}> include artists whose Sounds Like suggests the style</label>
      </div>
      ${extras.length || place || terms.length ? html`<div class="set">${extras.map(([k, l]) =>
        html`<span class="chip">${l}<button data-clear="${k}" aria-label="Remove: ${l}">×</button></span>`)}
        <a class="clear" href="${"/explore" + (sort !== "fresh" ? "?" + new URLSearchParams({ sort }) : "")}">Clear all</a></div>` : ""}
    </div>
    <div class="results">${rows.length ? cards(rows.slice(0, shown)) : html`<div class="empty">No artists match. Try "any style" (More filters), fewer styles, or a wider area.</div>`}</div>
    ${rows.length > shown ? html`<div class="more-results"><span id="shown"></span><button type="button" class="button ghost" id="show-more"></button></div>` : ""}`);

  view.querySelector("#f-place").onchange = e => set("place", e.target.value);
  view.querySelector("#f-sort").onchange = e => set("sort", e.target.value === "fresh" ? "" : e.target.value);
  view.querySelector("#f-mode").onchange = e => set("mode", e.target.value === "all" ? "" : e.target.value);
  view.querySelector("#f-recent").onchange = e => set("recent", e.target.value);
  view.querySelector("#f-inferred").onchange = e => set("inferred", e.target.checked ? "" : "0");
  view.querySelectorAll("[data-rm]").forEach(b => b.onclick = () => set("style", terms.filter(t => t !== b.dataset.rm).join(",")));
  view.querySelectorAll("[data-clear]").forEach(b => b.onclick = () => set(b.dataset.clear, ""));
  const info = view.querySelector(".head .info"), sortInfo = view.querySelector("#sort-info");
  info.onclick = () => {
    sortInfoOpen = !sortInfoOpen;
    info.setAttribute("aria-expanded", sortInfoOpen);
    sortInfo.hidden = !sortInfoOpen;
  };
  const toggle = view.querySelector(".more-toggle"), more = view.querySelector("#more");
  toggle.onclick = () => {
    moreOpen = !moreOpen;
    toggle.setAttribute("aria-expanded", moreOpen);
    more.hidden = !moreOpen;
  };

  // "add a style": styles in home.json, best match first, then the most used. Enter
  // with nothing suggested adds the typed text.
  const addStyle = t => set("style", [...terms, t].join(","));
  combobox(view.querySelector("#f-style"), view.querySelector("#f-suggest"), {
    idPrefix: "style-opt",
    options: q => bestMatches(home.styles.filter(s => !terms.includes(s.term)), s => fold(s.term), q,
      (a, b) => b.artists - a.artists, 8),
    item: s => html`<span>${s.term}</span><span class="kind">${s.artists}</span>`,
    pick: s => addStyle(s.term),
    enter: text => { const t = text.toLowerCase(); if (t && !terms.includes(t)) addStyle(t); },
  });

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
      addHTML(results, join(cards(rows.slice(n, n + PAGE_SIZE))));
      n = Math.min(rows.length, n + PAGE_SIZE);
      saveState({ shown: n });
      if (n >= rows.length) moreBtn.parentElement.remove(); else label();
    };
  }
}
