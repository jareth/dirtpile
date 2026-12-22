// Artist tiles, in lists and among related artists.
import { stubName, site, UNEARTHED } from "./data.js";
import { html, join } from "./html.js";
import { genreMark, markColour } from "./marks.js";
import { ago, CONNECTED, isFresh, REASONS } from "./model.js";

const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

// An artist tile. why: why it's in the list (html), if anything. groups: the related
// filters it belongs to, on related lists. Activity lines stack on the right when wide
// and run as one line when narrow (style.css, .item .act), so each ends with a hidden
// separator and a <br>.
export function card(a, why = "", groups = null) {
  const act = [
    a.latestUpload ? html`uploaded <b>${ago(a.latestUpload)}</b>` : "",
    a.reviews30 ? html`<b class="${a.reviewBuzz >= 4 ? "hot" : ""}">${a.reviews30}</b> review${a.reviews30 === 1 ? "" : "s"} in 30 days, ${a.reviews} total`
      : a.reviews ? plural(a.reviews, "review") : "",
    a.plays ? `${plural(a.plays, "play")}, last ${ago(a.lastPlayed)}` : "",
  ].filter(Boolean);
  const tags = a.tags.filter(t => !a.genres.some(g => g.toLowerCase() === t)).slice(0, 4);
  return html`<div class="item"${groupsAttr(groups)} style="--c:${markColour(a)}">${genreMark(a)}
    <div><a class="name" href="/artist/${encodeURIComponent(a.slug)}">${a.name}</a>${isFresh(a) ? html`<span class="fresh">fresh</span>` : ""}</div>
    <div class="place">${a.region ? html`<b>${a.region}</b><span class="st">, ${a.state}</span>` : ""}${a.region && a.genres.length ? " · " : ""}${a.genres.join(" / ")}</div>
    <div class="tags">${tags.map(t => html`<span>${t}</span>`)}</div>
    <div class="act">${join(act, html`<span class="sep"> · </span><br>`)}</div>
    ${why ? html`<div class="why">${why}</div>` : ""}
  </div>`;
}
const groupsAttr = groups => groups && html` data-groups="${groups.join(" ")}"`;

// Why an artist matched the chosen styles, when it isn't plain from its tags.
export function whyStyles(hits) {
  const why = hits.filter(Boolean).map(h =>
    h.via ? html`sounds like <b>${h.via}</b>, cited by ${h.term} artists`
    : h.as ? html`tagged <b>${h.as}</b>` : "").filter(Boolean);
  return why.length ? join(why, " · ") : "";
}

// r = [core row or linked-only slug, score x 100, ...reasons]; me = the page's artist.
// Returns {html, groups}: groups are the related-list filters it belongs to.
export function relatedCard(r, me) {
  const [target, , ...reasons] = r;
  const other = typeof target === "number" ? site.artists[target] : null;
  const name = other ? other.name : stubName(target) || target;
  const why = reasons.length ? join(reasons.map(([code, t]) => REASONS[code](t, me.name, name)), " · ") : "";
  const groups = [reasons.some(([code]) => CONNECTED.has(code)) && "connected",
    other && me.region && other.region === me.region && "local"].filter(Boolean);
  if (other) return { groups, html: card(other, why, groups) };
  return { groups, html: html`<div class="item"${groupsAttr(groups)}>${genreMark({ slug: String(target), genres: [], tags: [] })}
    <div><a class="name" href="${UNEARTHED + target}" target="_blank" rel="noopener">${name}</a></div>
    <div class="place">not in Dirtpile yet; opens Unearthed</div><div class="tags"></div><div class="act"></div>
    <div class="why">${why}</div></div>` };
}
