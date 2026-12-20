// One combobox for both boxes that suggest as you type (review Q2): the start box in
// the header and "add a style" on explore. The input filters a listbox; arrow keys move
// the highlight, Enter or a click picks, Escape or leaving the box closes the list.
import { html, join, setHTML } from "./html.js";

// For matching: lower case, accents removed.
export const fold = s => s.toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "");

// Items whose key (folded) matches q (folded), best first: keys starting with q, then
// with a word starting with q, then containing it; ties by order(a, b).
export function bestMatches(items, key, q, order, limit) {
  const rank = k => k.startsWith(q) ? 0 : k.includes(" " + q) ? 1 : k.includes(q) ? 2 : 9;
  return items.map(it => [rank(key(it)), it]).filter(([r]) => r < 9)
    .sort((a, b) => a[0] - b[0] || order(a[1], b[1])).slice(0, limit).map(([, it]) => it);
}

// input, list: the elements. idPrefix: for the options' ids. options(q): what to suggest
// for the folded text. item(option): its html. pick(option): chosen. enter(text): Enter
// with no list showing, if the box takes typed text too.
export function combobox(input, list, { idPrefix, options, item, pick, enter }) {
  let opts = [], on = 0;
  const close = () => {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-activedescendant", "");
  };
  const highlight = i => {
    on = i;
    list.querySelectorAll("li").forEach((li, j) => { li.classList.toggle("on", j === on); li.setAttribute("aria-selected", j === on); });
    input.setAttribute("aria-activedescendant", `${idPrefix}-${on}`);
  };
  const choose = i => {
    if (!opts[i]) return;
    close();
    pick(opts[i]);
  };
  input.addEventListener("input", () => {
    const q = fold(input.value.trim());
    opts = q ? options(q) : [];
    if (!opts.length) return close();
    setHTML(list, join(opts.map((o, i) => html`<li id="${idPrefix}-${i}" role="option" data-i="${i}">${item(o)}</li>`)));
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    highlight(0);
  });
  input.addEventListener("keydown", e => {
    const open = !list.hidden && opts.length > 0;
    if (open && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      highlight((on + (e.key === "ArrowDown" ? 1 : opts.length - 1)) % opts.length);
    } else if (e.key === "Enter" && (open || enter)) {
      e.preventDefault();
      if (open) choose(on); else enter(input.value.trim());
    } else if (e.key === "Escape" && open) close();
  });
  // mousedown, not click: it comes before the input's blur closes the list.
  list.addEventListener("mousedown", e => {
    const li = e.target.closest("li");
    if (li) { e.preventDefault(); choose(+li.dataset.i); }
  });
  input.addEventListener("blur", () => setTimeout(close, 150));
}
