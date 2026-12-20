// The home page: fresh artists, states and their regions, styles.
import { rowsToArtists, site } from "./data.js";
import { card } from "./cards.js";
import { html, setHTML } from "./html.js";
import { placeLink, STATE_NAMES } from "./model.js";
import { setTitle, view } from "./router.js";

let openState = "";  // the state whose regions are showing, still open after going back

export function renderHome() {
  const home = site.home;
  setTitle("");
  const fresh = rowsToArtists(home.fresh);
  const states = Object.entries(home.states).sort((a, b) => b[1] - a[1]);
  const regionsOf = st => home.regions.filter(r => r.state === st).sort((a, b) => b.artists - a.artists);
  const styles = home.styles.filter(s => s.artists >= 4).slice(0, 60);
  const total = home.counts.artists.toLocaleString();
  setHTML(view, html`
    <div class="head"><h1>Find new <span class="soft">local</span> music</h1>
      <p>${total} artists from triple j Unearthed, by region and style</p></div>
    <p class="intro">Start from somewhere near you or a style you like, then explore artists like them.
      Or search above for an artist you already know.</p>
    <h2>Fresh right now</h2>
    <div class="results fresh-list">${fresh.map(a => card(a))}</div>
    <p class="more"><a href="/explore">See all ${total} artists, freshest first</a></p>
    <h2>Local artists</h2>
    <div class="states">${states.map(([st, n]) => {
      const many = regionsOf(st).length > 1, name = STATE_NAMES[st] || st;
      return html`<div class="state st-${st}${many ? "" : " solo"}">
        <a href="${placeLink(st)}" title="${name}"><b>${st}</b><span class="n">${n.toLocaleString()}</span></a>
        ${many ? html`<button type="button" data-state="${st}" aria-expanded="false" aria-controls="state-regions"
          aria-label="Regions in ${name}"><i aria-hidden="true"></i></button>` : ""}
      </div>`;
    })}</div>
    <div id="state-regions" class="home-grid" hidden></div>
    <h2>Styles</h2>
    <div>${styles.map(s => html`<a class="chip" href="/explore?style=${encodeURIComponent(s.term)}">${s.term} <span class="n">${s.artists}</span></a>`)}</div>`);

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
    setHTML(panel, html`${st ? regionsOf(st).map(r =>
      html`<a href="${placeLink(r.region)}"><span>${r.region}</span><span class="n">${r.artists}</span></a>`) : ""}`);
  };
  view.querySelectorAll(".state button").forEach(b => b.onclick = () => show(openState === b.dataset.state ? "" : b.dataset.state));
  if (openState) show(openState);
}
