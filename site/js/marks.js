// Stand-in for artwork: each genre is a shape, coloured from the artist's tags and laid
// out off-centre by the slug, so artists with the same genres still look different.
// Variations tried: site/design/marks.html (readme, Design).
import { html } from "./html.js";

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

function hash32(s) {
  let h = 2166136261;
  for (const c of s) h = Math.imul(h ^ c.charCodeAt(0), 16777619) >>> 0;
  return h;
}
// Numbers in [0, 1) from a seed, the same sequence every time.
function seeded(seed) {
  let x = seed || 1;
  return () => {
    x = Math.imul(x ^ (x >>> 15), 2246822507) >>> 0;
    x ^= x >>> 13;
    return ((x >>> 0) % 1000) / 1000;
  };
}

function markShape(kind, x, y, s, rot, fill) {
  const turn = `rotate(${rot} ${x + s / 2} ${y + s / 2})`;
  const path = d => html`<path d="${d}" class="s" transform="${turn}" fill="${fill}"/>`;
  switch (kind) {
    case "circle": return html`<circle cx="${x + s / 2}" cy="${y + s / 2}" r="${s / 2}" class="s" transform="${turn}" fill="${fill}"/>`;
    case "half": return path(`M${x} ${y + s / 2}a${s / 2} ${s / 2} 0 0 1 ${s} 0z`);
    case "quarter": return path(`M${x} ${y}h${s}a${s} ${s} 0 0 1 -${s} ${s}z`);
    case "triangle": return path(`M${x} ${y + s}L${x + s * .55} ${y}L${x + s} ${y + s}z`);
    case "square": return html`<rect x="${x}" y="${y}" width="${s * .8}" height="${s * .8}" class="s" transform="${turn}" fill="${fill}"/>`;
    case "diamond": return path(`M${x + s / 2} ${y}L${x + s} ${y + s / 2}L${x + s / 2} ${y + s}L${x} ${y + s / 2}z`);
    case "arc": return path(`M${x} ${y + s}a${s} ${s} 0 0 1 ${s} -${s}v${s * .28}a${s * .72} ${s * .72} 0 0 0 -${s * .72} ${s * .72}z`);
    case "bars": return html`<g class="s" transform="${turn}" fill="${fill}">${[0, 1, 2].map(i =>
      html`<rect x="${x + i * s * .36}" y="${y}" width="${s * .2}" height="${s}"/>`)}</g>`;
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

// The colour of the mark's first shape (a card's cut corner takes it).
export const markColour = a => a.genres.some(g => GENRE_MARK[g]) ? markColours(a)[0] : "var(--ink3)";

// A genre's shape on its own, upright and centred, in the colour it has in the artist's
// mark: the icon at the start of a genre chip, so the chips explain the mark.
export function genreIcon(a, genre) {
  const i = a.genres.indexOf(genre), kind = GENRE_MARK[genre] || "circle";
  const fill = GENRE_MARK[genre] && i >= 0 ? markColours(a)[i] : "var(--ink3)";
  const s = kind === "half" ? 96 : 84, mid = (100 - s) / 2;
  const [x, y] = { half: [mid, 50 - s / 4], square: [50 - .4 * s, 50 - .4 * s], bars: [50 - .46 * s, mid] }[kind] || [mid, mid];
  return html`<svg class="gicon" viewBox="0 0 100 100" aria-hidden="true">${markShape(kind, x, y, s, 0, fill)}</svg>`;
}

// a: an artist (slug, genres, tags). Shapes by genre, colours by tag, layout by slug.
export function genreMark(a, size = 52) {
  const rand = seeded(hash32(a.slug)), colours = markColours(a);
  const shapes = (a.genres.length ? a.genres : [""]).map((g, i) => {
    const kind = GENRE_MARK[g] || "circle";
    const s = 46 + rand() * 26, x = 4 + rand() * (96 - s), y = 4 + rand() * (96 - s);
    return markShape(kind, r1(x), r1(y), r1(s), [0, 90, 180, 270][Math.floor(rand() * 4)], GENRE_MARK[g] ? colours[i] : "var(--ink3)");
  });
  return html`<svg class="mark" width="${size}" height="${size}" viewBox="0 0 100 100" aria-hidden="true"><rect class="bg" width="100" height="100"/>${shapes}</svg>`;
}
