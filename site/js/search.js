// The start box in the header: an artist, a region or a style, to start from.
import { site } from "./data.js";
import { bestMatches, combobox, fold } from "./combobox.js";
import { html } from "./html.js";
import { placeLink } from "./model.js";
import { go } from "./router.js";

let entries = [];

// What the box suggests for q (folded): best match first, then the shortest.
export const suggestions = q => bestMatches(entries, e => e.key, q, (a, b) => a.key.length - b.key.length, 12);

export function startSearch() {
  const { names, regions, styles } = site.home;
  entries = [
    ...names.map(([slug, name, region]) => ({ kind: "artist", label: name, sub: region || "", key: fold(name), href: `/artist/${encodeURIComponent(slug)}` })),
    ...regions.flatMap(r => [r.region, ...r.aliases].map(n => ({ kind: "region", label: n, sub: n === r.region ? r.state : `${r.region}, ${r.state}`, key: fold(n), href: placeLink(r.region) }))),
    ...styles.map(s => ({ kind: "style", label: s.term, sub: `${s.artists} artists`, key: fold(s.term), href: `/explore?style=${encodeURIComponent(s.term)}` })),
  ];
  const input = document.getElementById("start");
  combobox(input, document.getElementById("suggest"), {
    idPrefix: "start-opt",
    options: suggestions,
    item: e => html`<span>${e.label} <span class="kind">${e.sub}</span></span><span class="kind">${e.kind}</span>`,
    pick: e => { input.value = ""; go(e.href); },
  });
}
