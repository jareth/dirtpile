// The site's data, as build.py writes it (write_site there):
//   home.json first (regions, styles, artist names): enough for the home page and search;
//   <version>/core.json, one row per artist, in the background and before any list;
//   <version>/details/NN.json, one shard, when an artist page opens.
// Needs to be served over http (fetch doesn't work from file://).

const BUILD = "/data/build/";  // served from the site root, locally (serve.py) and live
export const UNEARTHED = "https://www.abc.net.au/triplejunearthed/artist/";

// What has loaded so far. Each part is set once, by loadHome or loadCore.
export const site = {
  home: null,     // home.json
  now: null,      // when the build ran: "3 days ago" counts from here
  artists: null,  // core rows as objects, in build order (related links point here)
  bySlug: null,   // slug -> artist
};

// Fetch JSON, trying again after a dropped connection or a request that stalls (the
// local dev server does both; so can a bad mobile connection). timeout is per try, in ms.
async function getJSON(url, { tries = 3, timeout = 10000 } = {}) {
  for (let i = 1; ; i++) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), timeout);
    try {
      const r = await fetch(url, { signal: stop.signal });
      if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
      return await r.json();
    } catch (e) {
      if (i >= tries || /HTTP 4/.test(e.message)) throw stop.signal.aborted ? new Error(`${url}: no response`) : e;
      await new Promise(res => setTimeout(res, 300 * i));
    } finally {
      clearTimeout(timer);
    }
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
  const home = await getJSON(`${BUILD}home.json`);
  home.styles = home.styles.map(([term, artists]) => ({ term, artists }));
  site.home = home;
  site.now = new Date(home.builtAt);
}

let coreLoad = null;
export function loadCore() {
  return coreLoad ||= getJSON(`${BUILD}${site.home.version}/core.json`, { timeout: 30000 }).then(core => {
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
