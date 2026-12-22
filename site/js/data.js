// The site's data, as build.py writes it (write_site there):
//   home.json first (regions, styles, artist names): enough for the home page and search;
//   <version>/core.json, one row per artist, in the background and before any list;
//   <version>/details/NN.json, one shard, when an artist page opens.
// Needs to be served over http (fetch doesn't work from file://).

const BUILD = "/data/build/";  // served from the site root, locally (serve.py) and live
// The data version the page was published with (deploy.py adds the tag), so a cached page
// always loads the data it went out with, from a folder that never changes. Locally there's
// no tag: home.json from the top of data/build/, which names the version.
const PINNED = document.querySelector('meta[name="data-version"]')?.content;
export const UNEARTHED = "https://www.abc.net.au/triplejunearthed/artist/";

// What has loaded so far. Each part is set once, by loadHome or loadCore.
export const site = {
  home: null,     // home.json
  now: null,      // when the build ran: "3 days ago" counts from here
  artists: null,  // core rows as objects, in build order (related links point here)
  bySlug: null,   // slug -> artist
};

// A file that didn't load. final: asking again won't help (a 4xx, or not JSON).
class LoadError extends Error {
  constructor(message, final) {
    super(message);
    this.final = final;
  }
}

// Fetch JSON, trying again after a dropped connection, a request that stalls or a server
// error (the local dev server drops and stalls; so can a bad mobile connection), but not
// after a 4xx or a file that isn't JSON (review Q6). idle is per try, in ms: a try is given
// up once no bytes have arrived for that long, so a stalled transfer is tried again within
// seconds, while a slow one that keeps moving is left to finish. (On the dev machine,
// antivirus web scanning cuts local transfers off partway and holds them for about 20
// seconds: project-history.md, Code notes.)
export async function getJSON(url, { tries = 3, idle = 6000 } = {}) {
  for (let i = 1; ; i++) {
    const stop = new AbortController();
    let timer;
    const moving = () => { clearTimeout(timer); timer = setTimeout(() => stop.abort(), idle); };
    moving();
    let error;
    try {
      const r = await fetch(url, { signal: stop.signal });
      if (!r.ok) {
        error = new LoadError(`${url}: HTTP ${r.status}`, r.status < 500);
      } else {
        const text = await readText(r, moving);
        try { return JSON.parse(text); } catch (e) { error = new LoadError(`${url}: not JSON`, true); }
      }
    } catch (e) {
      error = new LoadError(stop.signal.aborted ? `${url}: no response` : `${url}: ${e.message}`, false);
    } finally {
      clearTimeout(timer);
    }
    if (error.final || i >= tries) throw error;
    await new Promise(res => setTimeout(res, 300 * i));
  }
}

// A response's body as text, calling moving() as each piece arrives.
async function readText(r, moving) {
  const reader = r.body.getReader(), decoder = new TextDecoder();
  let text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return text + decoder.decode();
    moving();
    text += decoder.decode(value, { stream: true });
  }
}

// {fields, rows} (core.json, and home.json's fresh list) to artist objects.
export function rowsToArtists({ fields, rows }) {
  return rows.map(row => {
    const a = {};
    fields.forEach((f, i) => a[f] = row[i]);
    a.inferred = a.inferred.map(([term, weight, via]) => ({ term, weight, via }));
    return a;
  });
}

export async function loadHome() {
  const home = await getJSON(PINNED ? `${BUILD}${PINNED}/home.json` : `${BUILD}home.json`);
  home.styles = home.styles.map(([term, artists]) => ({ term, artists }));
  site.home = home;
  site.now = new Date(home.builtAt);
}

let coreLoad = null;
export function loadCore() {
  return coreLoad ||= getJSON(`${BUILD}${site.home.version}/core.json`).then(core => {
    site.artists = rowsToArtists(core);
    site.bySlug = new Map(site.artists.map(a => [a.slug, a]));
  }).catch(e => { coreLoad = null; throw e; });
}

// Detail shard for an artist: FNV-1a hash of the slug, as shard_of in build.py.
export function shardOf(slug) {
  let h = 0x811c9dc5;
  for (const b of new TextEncoder().encode(slug)) h = Math.imul(h ^ b, 0x01000193) >>> 0;
  return (h % 256).toString(16).padStart(2, "0");
}
export const detailShards = new Map();  // shard name -> its loaded (or loading) records
export async function loadDetails(slug) {
  const n = shardOf(slug);
  if (!detailShards.has(n)) {
    detailShards.set(n, getJSON(`${BUILD}${site.home.version}/details/${n}.json`)
      .catch(e => { detailShards.delete(n); throw e; }));
  }
  return (await detailShards.get(n))[slug] || {};
}

// A linked-only artist's name, or undefined. stubs is a plain object, so only its own
// keys count: stubs["constructor"] is Object's constructor function.
export function stubName(slug) {
  return Object.hasOwn(site.home.stubs, slug) ? site.home.stubs[slug] : undefined;
}
