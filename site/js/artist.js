// An artist's page: facts, styles, Sounds Like, links and related artists, plus the
// trail of artists followed to get here.
import { loadDetails, site, stubName, UNEARTHED } from "./data.js";
import { relatedCard } from "./cards.js";
import { html, join, setHTML } from "./html.js";
import { genreIcon, genreMark } from "./marks.js";
import { ago, placeLink } from "./model.js";
import { setTitle, showError, view } from "./router.js";

// The trail: the last 8 artist pages, kept for the browser tab. Whatever is stored, it
// is a list of strings: a bad value once stopped the app.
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

const artistLink = s => html`<a href="/artist/${encodeURIComponent(s)}">${site.bySlug.get(s).name}</a>`;
const styleLink = (t, cls = "chip") => html`<a class="${cls}" href="/explore?style=${encodeURIComponent(t)}">${t}</a>`;
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

// current(): still the page being shown (a newer route wins over a slow detail load).
export async function renderArtist(slug, current) {
  const a = site.bySlug.get(slug);
  if (!a) {
    const s = stubName(slug);
    setTitle(s || "Unknown artist");
    setHTML(view, html`<div class="empty">${s ? html`${s} hasn't been crawled yet. <a href="${UNEARTHED + slug}" target="_blank" rel="noopener">Open on Unearthed</a>` : "Unknown artist."}</div>`);
    return;
  }
  let d;
  try { d = await loadDetails(slug); } catch (e) { return showError(e); }
  if (!current()) return;
  pushTrail(slug);
  setTitle(a.name);
  const crumbs = trail.slice(0, -1).filter(s => site.bySlug.has(s)).map(artistLink);
  const topTags = a.tags.slice(0, 3);
  const localLike = `${placeLink(a.region || "")}&mode=any&style=${encodeURIComponent((topTags.length ? topTags : a.genres.map(g => g.toLowerCase())).join(","))}`;
  // build.py keeps only http(s) links; checked again here because they become hrefs.
  const links = Object.entries(d.links || {}).filter(([, v]) => /^https?:\/\//i.test(v))
    .map(([k, v]) => html`<a href="${v}" target="_blank" rel="noopener">${k}</a>`);
  // Related artists, with the groups the filter above the list can narrow to.
  const related = (d.related || []).map(r => relatedCard(r, a));
  const groups = [["connected", "Connected"], ["local", `In ${a.region || ""}`]]
    .map(([g, label]) => [g, label, related.filter(r => r.groups.includes(g)).length])
    .filter(([g, , n]) => n && n < related.length && (g !== "local" || a.region));
  const soundsLike = (d.soundsLike || []).join(", ");
  const where = html`${a.region ? html`<a href="${placeLink(a.region)}">${a.region}</a>, ${a.state}` : ""}${a.region && a.genres.length ? " · " : ""}${a.genres.join(" / ")}`;

  setHTML(view, html`
    ${crumbs.length ? html`<div class="trail">Your path: ${join(crumbs, " → ")} → <b>${a.name}</b></div>` : ""}
    <div class="head artist-head${a.state ? " st-" + a.state : ""}">${genreMark(a, 96)}<h1>${a.name}</h1>
      <p>${where}</p></div>
    ${d.summary ? html`<p class="summary">${d.summary}</p>` : ""}
    <p><a class="button" href="${UNEARTHED + a.slug}" target="_blank" rel="noopener">Listen on Unearthed</a>
       <a class="button ghost" href="${localLike}">More like this in ${a.region || "their region"}</a></p>
    <div class="facts">
      <div><b>${a.latestUpload ? ago(a.latestUpload) : "unknown"}</b>latest upload</div>
      <div><b>${plural(a.plays, "radio play")}</b>${a.lastPlayed ? `last ${ago(a.lastPlayed)}` : "not played yet"}</div>
      <div><b>${plural(a.reviews, "review")}</b>${a.lastReviewed ? `last ${ago(a.lastReviewed)}` : "none yet"}</div>
    </div>
    <div class="two artist-info">
      <div>
        <h2>Style</h2>
        <div>${a.genres.map(g => html`<a class="chip genre" href="/explore?style=${encodeURIComponent(g.toLowerCase())}">${genreIcon(a, g)}${g}</a>`)}${a.tags.map(t => styleLink(t))}</div>
        ${a.inferred.length ? html`<div class="derived">${a.inferred.slice(0, 6).map(i => html`<a class="chip inferred" href="/explore?style=${encodeURIComponent(i.term)}" title="via ${i.via}">${i.term}</a>`)}<button type="button" class="info" aria-expanded="false" aria-controls="derived-info" aria-label="How the dashed styles are worked out">i</button></div>
        <div id="derived-info" class="info-panel" hidden>
          <p>The dashed styles come from who the artist says they sound like. Other Unearthed artists name the same acts in their Sounds Like, and tag themselves with styles. When enough of the artists naming an act share a style, that style is suggested for everyone who names it.</p>
          <p>For example, if most artists who say they sound like Daft Punk tag themselves house, an artist who also names Daft Punk is suggested house. A style needs at least two other artists behind it, and styles the artist already uses aren't repeated. On a computer, hover over a dashed style to see the act it came from.</p>
        </div>` : ""}
      </div>
      <div>
        <h2>Sounds like</h2>
        <p class="soundslike">${soundsLike || html`<span class="muted">not given</span>`}</p>
        ${links.length ? html`<p class="links">${join(links, " · ")}</p>` : ""}
      </div>
    </div>
    <div class="rel-head"><h2>Related artists</h2>
      ${groups.length ? html`<div class="rel-filter" role="group" aria-label="Show related artists">
        <button type="button" data-g="" aria-pressed="true">All ${related.length}</button>${groups.map(([g, label, n]) =>
        html`<button type="button" data-g="${g}" aria-pressed="false">${label} ${n}</button>`)}</div>` : ""}</div>
    <div class="results related">${related.length ? related.map(r => r.html) : html`<div class="empty">No related artists yet.</div>`}</div>`);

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
