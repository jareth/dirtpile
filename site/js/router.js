// Pages and links. Clean URLs: /explore?place=Brisbane, /artist/nuera. The host (and
// serve.py) answers every page path with index.html; links inside the site are handled
// here, without a reload.
import { html, setHTML } from "./html.js";

export const view = document.getElementById("view");  // where pages are drawn

export const showError = e => setHTML(view, html`<div class="empty">Couldn't load the data: ${e.message}. Run <code>py build.py</code> and serve the project folder over http.</div>`);

// Tab title for each page.
export const setTitle = t => { document.title = t ? `${t} · Topsoil` : "Topsoil: new local music from triple j Unearthed"; };
// Screen readers: changes that don't move focus (a new result count) are read from here.
export const announce = t => { const el = document.getElementById("announce"); el.textContent = ""; setTimeout(() => el.textContent = t, 50); };

// A path segment as text, or "" if its %-escapes aren't valid UTF-8 (/artist/%E0 once
// threw here and left the page on "Loading artists…").
export function decodeSlug(part) {
  try { return decodeURIComponent(part); } catch (e) { return ""; }
}

// Each history entry remembers its scroll position (and how many artists a list was
// showing), so Back returns to the same spot in a long list.
export const saveState = patch => history.replaceState({ ...(history.state || {}), ...patch }, "");

let showPage = null;  // ({parts, q, saved, current}) -> draws the page; false if it couldn't
let scrollTimer = 0;
let renderSeq = 0;    // a newer route wins over a render still waiting for data
let lastPage = null;  // "explore", "artist/slug" or "": a different page moves focus to its heading

export function go(url) {
  if (url !== location.pathname + location.search) history.pushState(null, "", url);
  render();
}

export function startRouter(show) {
  showPage = show;
  addEventListener("popstate", render);
  // New tab and modified clicks are left to the browser.
  document.addEventListener("click", e => {
    const link = e.target.closest && e.target.closest("a[href^='/']");
    if (!link || link.target || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    go(link.getAttribute("href"));
  });
  addEventListener("scroll", () => {
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(() => saveState({ y: scrollY }), 150);
  }, { passive: true });
  document.addEventListener("click", () => saveState({ y: scrollY }), true);  // before a link leaves the page
  render();
}

async function render() {
  const seq = ++renderSeq;
  clearTimeout(scrollTimer);
  const saved = history.state || {};
  const parts = location.pathname.split("/").filter(Boolean);
  const q = new URLSearchParams(location.search.slice(1));
  // A filter change redraws the explore page: keep focus on the control that changed it.
  const focused = document.activeElement, focusId = focused && focused.id;
  const inFilters = !!(focused && focused.closest && focused.closest(".filters"));
  const page = parts[0] === "artist" ? "artist/" + parts[1] : parts[0] || "";
  window.scrollTo(0, 0);
  const drawn = await showPage({ parts, q, saved, current: () => seq === renderSeq });
  if (drawn === false || seq !== renderSeq) return;
  if (saved.y) window.scrollTo(0, saved.y);
  if (page !== lastPage && lastPage !== null) {
    const h1 = view.querySelector("h1");
    if (h1) { h1.tabIndex = -1; h1.focus({ preventScroll: true }); }
  } else if (page === lastPage && inFilters) {
    const el = (focusId && document.getElementById(focusId)) || view.querySelector("#f-style");
    if (el) el.focus({ preventScroll: true });
  }
  lastPage = page;
}
