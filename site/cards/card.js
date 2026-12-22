// Share cards (card.html). cards.py calls drawCard with what a card shows, so the page
// loads no data of its own:
//   an artist (cards.py card_inputs): the artist page's heading block, its Style section,
//     then the logo and Sounds like. Only stable facts, no dates or counts, as previews
//     are cached for weeks, and no review text.
//   a group, a state, region or style (groups.py card_inputs; layout H): the banner, then
//     its four freshest artists, one line each.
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
    <div class="foot"><div class="brand"><i class="logo"></i>dirtpile</div>${
      a.soundsLike.length ? html`<div class="sounds">Sounds like ${a.soundsLike.join(", ")}</div>` : ""}</div>
  </div>`;
}

function groupCard(g) {
  return html`<div class="card group ${g.state ? "st-" + g.state : "sc-" + g.colour}">
    <div class="block"><div><div class="kicker">${g.kicker}</div>
      <div class="name">${g.title}</div><div class="where">${g.headline}</div></div></div>
    <div class="list"><div class="label">${g.label}</div>
      ${g.artists.map(a => html`<div class="row">${genreMark(a, 50)}<span><b>${a.name}</b>${
        a.about ? html`<span class="about"> – ${a.about}</span>` : ""}</span></div>`)}</div>
    <div class="foot"><div class="brand"><i class="logo"></i>dirtpile</div></div>
  </div>`;
}

// The name: the largest size that fits on one line, else two lines at the smallest, so a
// wrapped name never makes the colour block taller than that.
function fitName(el) {
  const fits = px => { el.style.fontSize = px + "px"; return el.scrollHeight <= px * 1.15; };
  if (!fits(100) && !fits(84)) el.style.fontSize = "66px";
}

// a: an artist's or a group's card inputs (kind "group"). Resolves once the card is
// ready to screenshot.
window.drawCard = async a => {
  setHTML(document.body, a.kind === "group" ? groupCard(a) : card(a));
  await document.fonts.ready;
  fitName(document.querySelector(".name"));
  return true;
};
// Load the fonts before the first card, so it doesn't wait for them.
document.fonts.load("500 100px Syne").then(() => document.fonts.load("28px 'DM Sans'"))
  .finally(() => { document.body.dataset.ready = "1"; });
