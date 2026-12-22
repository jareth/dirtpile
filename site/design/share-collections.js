// Mockups: share cards for explore links to one place (state or region) or one style.
// Layouts E, F, G (first round) and H, each for a region, a state and a style, from the real data.
// Open /design/share-collections.html?c=<id>&l=<E|F|G> for one card (1200x630).
import { loadCore, loadHome, site } from "../js/data.js";
import { genreIcon, genreMark } from "../js/marks.js";
import { html, setHTML } from "../js/html.js";
import { freshness, STATE_NAMES, styleMatch } from "../js/model.js";

const GENRES = ["Indie", "Jazz", "Roots", "Pop", "Soul", "Ambient", "Rock", "Punk", "Electronic", "Beats", "Reggae",
  "EDM", "Dance", "R&B", "Country", "Funk", "Hip Hop", "Hardcore", "Experimental", "Metal", "Reggaeton", "Folk",
  "Acoustic", "Blues"];
const COLLECTIONS = {
  brisbane: { place: "Brisbane" },
  vic: { place: "VIC" },
  shoegaze: { style: "shoegaze" },
  hiphop: { style: "hip hop" },
  long: { place: "New England North West" },
};
const STYLE_COLOURS = ["#7a5cff", "#ff8fc7", "#ff6a4d", "#46c1ff", "#e9e04a"];
const hash = s => [...s].reduce((h, c) => Math.imul(h ^ c.charCodeAt(0), 16777619) >>> 0, 2166136261);

function collect(c) {
  const isState = c.place && STATE_NAMES[c.place];
  const list = site.artists.filter(a => c.place ? (isState ? a.state === c.place : a.region === c.place)
    : styleMatch(a, [c.style], false)[0]);
  const count = (key) => {
    const n = new Map();
    for (const a of list) for (const k of key(a)) n.set(k, (n.get(k) || 0) + 1);
    return [...n].sort((x, y) => y[1] - x[1]);
  };
  const genres = count(a => a.genres).filter(([g]) => !c.style || g.toLowerCase() !== c.style);
  const tags = count(a => a.tags.filter(t => !a.genres.some(g => g.toLowerCase() === t) && t !== c.style));
  const states = count(a => a.state ? [a.state] : []);
  const places = count(a => a.region ? [a.region] : []);
  const fresh = [...list].sort((x, y) => freshness(y) - freshness(x)).slice(0, 9);
  const region = c.place && !isState && site.home.regions.find(r => r.region === c.place);
  const state = isState ? c.place : region ? region.state : "";
  const title = c.style ? c.style[0].toUpperCase() + c.style.slice(1) : isState ? STATE_NAMES[c.place] : c.place;
  const isGenre = c.style && GENRES.some(g => g.toLowerCase() === c.style);
  return { ...c, list, genres, tags, states, places, fresh, state, title, isGenre,
    where: c.style ? "" : isState ? "" : state,
    colour: c.style ? STYLE_COLOURS[hash(c.style) % STYLE_COLOURS.length] : "" };
}

// The collection's own mark: its top genres as shapes, as an artist's mark draws them.
const groupArtist = k => ({ slug: k.title, genres: k.genres.slice(0, 3).map(g => g[0]), tags: [] });
const groupMark = (k, size) => genreMark(groupArtist(k), size);
const icon = (k, g) => genreIcon(groupArtist(k), g);
const n = x => x.toLocaleString();
const pct = (x, k) => Math.round(100 * x / k.list.length);
const kind = k => k.style ? (k.isGenre ? "Genre" : "Style") : STATE_NAMES[k.place] ? "State" : "Region";
const headline = k => k.style ? `${n(k.list.length)} artists tagged ${k.style}` : `${n(k.list.length)} local artists`;
const stateClass = k => k.state ? `st-${k.state}` : "";
const blockStyle = k => k.colour ? `--sc:${k.colour};--sc-ink:${k.colour === "#7a5cff" ? "#fff" : "#16151d"}` : "";
const styleChips = (k, many) => html`${k.genres.slice(0, many).map(([g, x]) => html`<span class="chip genre">${icon(k, g)}${g}</span>`)}${
  k.tags.slice(0, 8).map(([t]) => html`<span class="chip">${t}</span>`)}`;
const placeChips = k => k.places.slice(0, 8).map(([p]) => html`<span class="chip">${p}</span>`);
const brand = html`<div class="brand"><i class="logo"></i>dirtpile</div>`;

// E: the artist card's banner, with the collection's mark; styles, then fresh artists.
function layoutE(k) {
  return html`<div class="card E ${stateClass(k)}" style="${blockStyle(k)}">
    <div class="block">${groupMark(k, 170)}<div><div class="kicker">${kind(k)}${k.where ? html` · ${k.where}` : ""}</div>
      <div class="name">${k.title}</div><div class="where">${headline(k)}</div></div></div>
    <div class="style"><div class="label">${k.style ? "Mostly" : "Top styles"}</div>
      <div class="chips">${k.style ? placeChips(k) : styleChips(k, 3)}</div>
      <div class="label">Fresh right now</div>
      <div class="freshrow">${k.fresh.slice(0, 4).map(a => html`<span>${genreMark(a, 40)}${a.name}</span>`)}</div></div>
    <div class="foot">${brand}</div></div>`;
}

// F: a wall of fresh artists' marks on the left, the name and styles on the right.
function layoutF(k) {
  return html`<div class="card F ${stateClass(k)}" style="${blockStyle(k)}">
    <div class="wall">${k.fresh.slice(0, 9).map(a => genreMark(a, 168))}</div>
    <div class="side"><div class="block"><div class="kicker">${kind(k)}${k.where ? html` · ${k.where}` : ""}</div>
      <div class="name">${k.title}</div><div class="where">${headline(k)}</div></div>
      <div class="chips">${k.style ? placeChips(k) : styleChips(k, 3)}</div>
      <div class="foot">${brand}<span class="fresh-names">${k.fresh.slice(0, 2).map(a => a.name).join(", ")} and more</span></div></div></div>`;
}

// G: the mix. A place shows its genres, a style shows its states, in a stacked bar.
function layoutG(k) {
  const parts = k.style ? k.states.slice(0, 5).map(([s, x]) => ({ label: s, x, cls: `st-${s}` }))
    : k.genres.slice(0, 5).map(([g, x]) => ({ label: g, x, g }));
  const fills = ["#7a5cff", "#ff8fc7", "#46c1ff", "#e9e04a", "#ff6a4d"];
  return html`<div class="card G ${stateClass(k)}" style="${blockStyle(k)}">
    <div class="top"><div class="tab"></div><div><div class="kicker">${kind(k)}${k.where ? html` · ${k.where}` : ""}</div>
      <div class="name">${k.title}</div></div><div class="count"><b>${n(k.list.length)}</b>${k.style ? "artists" : "local artists"}</div></div>
    <div class="mix">${parts.map((p, i) => html`<div class="seg ${p.cls || ""}" style="flex:${p.x};${p.g ? `--seg:${fills[i]}` : ""}"></div>`)}</div>
    <div class="legend">${parts.map((p, i) => html`<div class="lab ${p.cls || ""}" style="${p.g ? `--seg:${fills[i]}` : ""}">${
      p.g ? genreIcon({ slug: "", genres: [p.g], tags: [] }, p.g) : html`<i class="sw"></i>`}${p.label} <span>${Math.round(100 * p.x / k.list.length)}%</span></div>`)}</div>
    <div class="foot">${brand}<span class="fresh-names">Fresh: ${k.fresh.slice(0, 3).map(a => a.name).join(", ")}</span></div></div>`;
}

// H: E's banner without the mark, then the four freshest artists, one line each: their
// genres on a place's card, where they're from on a style's card.
function layoutH(k) {
  const about = a => k.style ? [a.region, a.state].filter(Boolean).join(", ") : a.genres.join(", ");
  return html`<div class="card H ${stateClass(k)}" style="${blockStyle(k)}">
    <div class="block"><div><div class="kicker">${kind(k)}${k.where ? html` · ${k.where}` : ""}</div>
      <div class="name">${k.title}</div><div class="where">${headline(k)}</div></div></div>
    <div class="list"><div class="label">Fresh right now</div>
      ${k.fresh.slice(0, 4).map(a => html`<div class="row">${genreMark(a, 50)}<span><b>${a.name}</b>${
        about(a) ? html`<span class="about"> – ${about(a)}</span>` : ""}</span></div>`)}</div>
    <div class="foot">${brand}</div></div>`;
}

const LAYOUTS = { E: layoutE, F: layoutF, G: layoutG, H: layoutH };

function fitName(el) {
  for (const px of [100, 84, 72]) {
    el.style.fontSize = px + "px";
    if (el.scrollHeight <= px * 1.15 && el.scrollWidth <= el.clientWidth) return;
  }
  el.style.fontSize = "60px";
}

// drawMock(c, l) draws one card (the mockup script calls it for each).
window.drawMock = async (c, l) => {
  setHTML(document.body, LAYOUTS[l](collect(COLLECTIONS[c])));
  await document.fonts.ready;
  document.querySelectorAll(".name").forEach(fitName);
  return true;
};
(async () => {
  await loadHome();
  await loadCore();
  const q = new URLSearchParams(location.search);
  await window.drawMock(q.get("c") || "brisbane", q.get("l") || "E");
  document.body.dataset.ready = "1";
})();
