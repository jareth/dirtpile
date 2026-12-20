// HTML from templates (review K2). html`<p>${text}</p>` escapes every value put into it,
// unless the value is itself html`...` (a nested template), so markup can never come
// from the data: the kind of bug behind S1. Pages reach the DOM only through setHTML
// and addHTML, which refuse plain strings.

const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = s => String(s).replace(/[&<>"']/g, c => ENTITIES[c]);

class Html {
  constructor(text) { this.text = text; }
  toString() { return this.text; }
}

// One value in a template: html as it is, a list item by item, nothing for null,
// undefined and false, anything else as escaped text.
const part = v => v instanceof Html ? v.text
  : Array.isArray(v) ? v.map(part).join("")
  : v == null || v === false ? "" : esc(v);

export const html = (strings, ...values) =>
  new Html(strings.reduce((out, s, i) => out + part(values[i - 1]) + s));

// Items (html or text) with a separator between them.
export const join = (items, sep = "") => new Html(items.map(part).join(part(sep)));

function checked(h) {
  if (!(h instanceof Html)) throw new TypeError("expected html`...`, not a string");
  return h.text;
}
export const setHTML = (el, h) => { el.innerHTML = checked(h); };
export const addHTML = (el, h) => { el.insertAdjacentHTML("beforeend", checked(h)); };
