// An artist's share card (card.html): the artist page's heading block, its Style section,
// then the logo and Sounds like. cards.py calls drawCard with what the card shows
// (card_inputs there: only stable facts, no dates or counts, as previews are cached for
// weeks, and no review text), so the page loads no data of its own.
import { genreIcon, genreMark } from "../js/marks.js";
import { html, setHTML } from "../js/html.js";

function card(a) {
  return html`<div class="card st-${a.state}">
    <div class="block">${genreMark(a, 170)}<div><div class="name">${a.name}</div>
      ${a.region ? html`<div class="where">${a.region}, ${a.state}</div>` : ""}</div></div>
    <div class="style"><div class="label">Style</div>
      <div class="chips">${a.genres.map(g => html`<span class="chip genre">${genreIcon(a, g)}${g}</span>`)}${
        a.tags.map(t => html`<span class="chip">${t}</span>`)}</div>
      ${a.inferred.length ? html`<div class="chips">${a.inferred.map(t => html`<span class="chip inferred">${t}</span>`)}</div>` : ""}
    </div>
    <div class="foot"><div class="brand"><i class="logo"></i>topsoil</div>${
      a.soundsLike.length ? html`<div class="sounds">Sounds like ${a.soundsLike.join(", ")}</div>` : ""}</div>
  </div>`;
}

// The name: the largest size that fits on one line, else two lines at the smallest, so a
// wrapped name never makes the colour block taller than that.
function fitName(el) {
  const fits = px => { el.style.fontSize = px + "px"; return el.scrollHeight <= px * 1.15; };
  if (!fits(100) && !fits(84)) el.style.fontSize = "66px";
}

// a: {slug, name, region, state, genres, tags, inferred, soundsLike}. Resolves once the
// card is ready to screenshot.
window.drawCard = async a => {
  setHTML(document.body, card(a));
  await document.fonts.ready;
  fitName(document.querySelector(".name"));
  return true;
};
// Load the fonts before the first card, so it doesn't wait for them.
document.fonts.load("500 100px Syne").then(() => document.fonts.load("28px 'DM Sans'"))
  .finally(() => { document.body.dataset.ready = "1"; });
