// Dirtpile explorer: the site's entry point (index.html loads it as a module). Loads
// home.json, then draws the page the URL names; core.json follows in the background.
import { loadCore, loadHome, site } from "./data.js";
import { renderArtist } from "./artist.js";
import { renderExplore } from "./explore.js";
import { renderHome } from "./home.js";
import { PORTFOLIO, renderTerms } from "./terms.js";
import { html, setHTML } from "./html.js";
import { decodeSlug, showError, startRouter, view } from "./router.js";
import { startSearch } from "./search.js";

// Draws the page for a route (see router.js); false if the artists couldn't load.
async function showPage({ parts, q, saved, current }) {
  const artist = parts[0] === "artist" && parts[1];
  if ((artist || parts[0] === "explore") && !site.bySlug) {
    // As index.html's placeholder: no h1 (it would take focus as a new page's heading).
    setHTML(view, html`<div class="loading" role="status">
      <div class="head"><p class="title">Loading ${site.home.counts.artists.toLocaleString()} artists…</p>
        <p>The full artist list is the site's biggest download. On a slow connection this can take a moment.</p></div>
      <div class="ghosts" aria-hidden="true">${[1, 2, 3, 4, 5].map(() => html`<i></i>`)}</div></div>`);
    try { await loadCore(); } catch (e) { showError(e); return false; }
    if (!current()) return false;
  }
  if (artist) await renderArtist(decodeSlug(parts[1]), current);
  else if (parts[0] === "explore") renderExplore(q, saved);
  else if (parts[0] === "terms") renderTerms();
  else renderHome();
}

(async function start() {
  try { await loadHome(); } catch (e) { return showError(e); }
  const { counts, airplayFrom, builtAt } = site.home;
  startSearch();
  setHTML(document.getElementById("foot"), html`<p>Dirtpile is an independent project, not affiliated with the ABC or
    triple j. ${counts.artists.toLocaleString()} artists from public triple j Unearthed pages, airplay from
    ${counts.episodes.toLocaleString()} episodes since ${airplayFrom}, updated ${builtAt.slice(0, 10)}.
    Listen, see artwork and read reviews on Unearthed.</p>
    <p class="links"><a href="/terms">Terms and privacy</a><a href="${PORTFOLIO}">Made by Jareth</a></p>`);
  startRouter(showPage);
  loadCore().catch(() => {});  // in the background, so explore views open without a wait
})();
