// What the pages say about artists: how long ago, how fresh, how well they match chosen
// styles, why two are related. freshness and REASONS must match build.py (render tests).
import { site } from "./data.js";

export const daysAgo = d => d ? (site.now - new Date(d)) / 864e5 : Infinity;
export function ago(d) {
  if (!d) return "never";
  const n = daysAgo(d);
  if (n < 1.5) return "today";
  if (n < 14) return `${Math.round(n)} days ago`;
  if (n < 60) return `${Math.round(n / 7)} wk ago`;
  if (n < 365) return `${Math.round(n / 30)} mo ago`;
  return `${(n / 365).toFixed(1)} yr ago`;
}

// Activity that says an artist is fresh: new uploads and reviews. Radio play isn't
// included, because stations (triple j especially) keep playing older popular tracks.
export const lastActive = a => [a.latestUpload, a.lastReviewed].filter(Boolean).sort().pop();

// Freshness, about 0 to 4:
//   upload  0-2  2 for an upload today, 0.74 after two months
//   reviews 0-2  from reviewBuzz (recent reviews, each fading over ~3 weeks); about 1.7
//                for 20 reviews in the last 10 days, 1 for 5 this week
//   airplay 0-0.2  plays in the last 90 days, a tie-breaker only
export function freshness(a) {
  const upload = a.latestUpload ? 2 * Math.exp(-daysAgo(a.latestUpload) / 60) : 0;
  const reviews = 2 * (1 - Math.exp(-(a.reviewBuzz || 0) / 8));
  const airplay = 0.05 * Math.log1p(a.plays90 || 0);
  return upload + reviews + airplay;
}
// Badge: a recent upload, or a run of recent reviews.
export const isFresh = a => daysAgo(a.latestUpload) < 45 || (a.reviewBuzz || 0) >= 4;

// How well an artist matches the chosen style terms. Own tags and genres count fully;
// styles inferred from Sounds Like references count by their weight.
export function styleMatch(a, terms, useInferred) {
  const own = new Set([...a.tags, ...a.genres.map(g => g.toLowerCase())]);
  const hits = [];
  for (const t of terms) {
    if (own.has(t)) { hits.push({ term: t, w: 1 }); continue; }
    const partial = [...own].find(o => o.includes(t) && t.length >= 4);
    if (partial) { hits.push({ term: t, w: 0.8, as: partial }); continue; }
    if (useInferred) {
      const inf = a.inferred.find(i => i.term === t || (t.length >= 4 && i.term.includes(t)));
      if (inf) { hits.push({ term: t, w: 0.5 * inf.weight + 0.2, via: inf.via }); continue; }
    }
    hits.push(null);
  }
  return hits;
}

// Related-artist reasons, [code] or [code, text]; codes as R_* in build.py.
const [R_REVIEWED, R_REVIEWED_BY, R_SAYS_LIKE, R_CITED_BY] = [0, 1, 2, 3];
export const REASONS = [
  (t, me, them) => `${me} reviewed ${them}`,
  (t, me, them) => `${them} reviewed ${me}`,
  (t, me, them) => `${me} say they sound like ${them}`,
  (t, me, them) => `${them} say they sound like ${me}`,
  t => `both sound like ${t}`,
  t => `both tagged ${t}`,
  t => `same genres: ${t}`,
];
// Connected: they reviewed each other, or one names the other in Sounds Like.
export const CONNECTED = new Set([R_REVIEWED, R_REVIEWED_BY, R_SAYS_LIKE, R_CITED_BY]);

// place= in an explore link: a state code (QLD) or a region name (Brisbane).
export const placeLink = place => `/explore?place=${encodeURIComponent(place)}`;
export const STATE_NAMES = { ACT: "Australian Capital Territory", NSW: "New South Wales", NT: "Northern Territory",
  QLD: "Queensland", SA: "South Australia", TAS: "Tasmania", VIC: "Victoria", WA: "Western Australia" };
