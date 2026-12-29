// Shared page behaviour, plus `api()` for the few flows that use the JSON API
// from JavaScript (camera, uploads, barcode, OCR — DESIGN.md "Front-end").

/** An error response from /api/v1: `code`, `message`, `details` as sent. */
export class ApiError extends Error {
  constructor(status, { code = "error", message = "Request failed.", details = {} } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

/**
 * Call the JSON API. Pass `json` for a JSON body or `form` (a FormData) for an
 * upload. Always sends X-Requested-With (the CSRF check needs it for uploads
 * and body-less writes). A 401 sends the page to the login screen.
 */
export async function api(method, path, { json, form } = {}) {
  const headers = { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" };
  let body;
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(json);
  } else if (form !== undefined) {
    body = form;  // the browser sets the multipart boundary
  }
  const resp = await fetch(`/api/v1${path}`, {
    method, headers, body, credentials: "same-origin",
  });
  if (resp.status === 401) {
    const here = location.pathname + location.search;
    location.assign(`/login?next=${encodeURIComponent(here)}`);
    throw new ApiError(401, { code: "unauthorized", message: "Log in first." });
  }
  if (resp.status === 204) return null;
  const data = await resp.json().catch(() => null);
  if (!resp.ok) throw new ApiError(resp.status, data?.error);
  return data;
}

/** Show a message in the page's #flash area (what htmx errors do too). */
export function flash(message) {
  const box = document.getElementById("flash");
  if (!box) return;
  const p = document.createElement("p");
  p.className = "flash flash-error";
  p.setAttribute("role", "alert");
  p.textContent = message;
  box.replaceChildren(p);
}

// --- label photos -----------------------------------------------------------------------

const LONG_EDGE = 1600;  // DESIGN.md: photos resized client-side before upload
const JPEG_QUALITY = 0.85;

/** A JPEG no longer than LONG_EDGE on its long side, or null if the browser
 *  can't decode the image (e.g. HEIC outside Safari): the server handles those. */
export async function resizePhoto(file) {
  let bitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    return null;
  }
  const scale = Math.min(1, LONG_EDGE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
  return blob && new File([blob], "label.jpg", { type: "image/jpeg" });
}

// GET forms (the Cellar search) leave unset fields out of the URL:
// "/wines?q=ridge", not "/wines?q=ridge&country=&grape=".
document.addEventListener("htmx:configRequest", (event) => {
  if (event.detail.verb !== "get") return;
  const data = event.detail.formData;
  for (const name of new Set(data.keys())) {
    if (data.getAll(name).every((value) => value === "")) data.delete(name);
  }
});

// A new request clears the last error message.
document.addEventListener("htmx:beforeRequest", () => {
  document.getElementById("flash")?.replaceChildren();
});

// Network failures (server down, Tailscale off) would otherwise be silent.
document.addEventListener("htmx:sendError", () => {
  flash("Couldn't reach the server. Check the connection and try again.");
});

// "/" focuses the page's search box, unless you're already typing somewhere.
document.addEventListener("keydown", (event) => {
  if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
  const target = event.target;
  if (target.closest?.("input, textarea, select, [contenteditable]")) return;
  const search = document.querySelector("[data-search]");
  if (search) {
    event.preventDefault();
    search.focus();
    search.select?.();
  }
});

// Tables of rows that open a page (the Cellar): click a row, or move through
// them with ↑/↓ (also from the search box) and open one with Enter.
document.addEventListener("keydown", (event) => {
  if (!["ArrowDown", "ArrowUp", "Enter"].includes(event.key)) return;
  if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
  const table = document.querySelector("table[data-rows]");
  if (!table) return;
  const target = event.target;
  const typing = target.closest?.("input, textarea, select, [contenteditable]");
  if (typing && !target.matches("[data-search]")) return;
  const rows = [...table.querySelectorAll("tbody tr[data-href]")];
  if (!rows.length) return;
  let index = rows.findIndex((row) => row.classList.contains("sel"));
  if (event.key === "Enter") {
    if (index < 0) return;  // nothing picked: Enter submits the search as usual
    event.preventDefault();
    openRow(rows[index]);
    return;
  }
  event.preventDefault();
  index = event.key === "ArrowDown" ? Math.min(index + 1, rows.length - 1) : Math.max(index - 1, 0);
  rows.forEach((row) => row.classList.remove("sel"));
  rows[index].classList.add("sel");
  rows[index].scrollIntoView({ block: "nearest" });
});

document.addEventListener("click", (event) => {
  const row = event.target.closest?.("tr[data-href]");
  if (!row || event.target.closest("button, input, select, label")) return;
  const link = event.target.closest("a");
  const modified = event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0;
  if (link && modified) return;  // the browser opens the wine's link in a new tab
  event.preventDefault();
  if (modified) window.open(row.dataset.href, "_blank");
  else openRow(row);
});

// --- side panel (Cellar, wide screens) ---------------------------------------------

const wideScreen = window.matchMedia("(min-width: 1000px)");

/** Open a row's wine: in the side panel when there's room, else as a page. */
function openRow(row) {
  const panel = document.getElementById("panel");
  if (!panel || !wideScreen.matches) {
    location.assign(row.dataset.href);
    return;
  }
  document.querySelectorAll("tr.sel").forEach((r) => r.classList.remove("sel"));
  row.classList.add("sel");
  htmx.ajax("GET", row.dataset.href, { target: "#panel", swap: "innerHTML" }).then(() => {
    panel.hidden = false;
    document.body.classList.add("panel-open");
  });
}

function closePanel() {
  const panel = document.getElementById("panel");
  if (!panel || panel.hidden) return false;
  panel.hidden = true;
  panel.replaceChildren();
  document.body.classList.remove("panel-open");
  return true;
}

document.addEventListener("click", (event) => {
  if (event.target.closest?.("[data-close-panel]")) closePanel();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && closePanel()) event.preventDefault();
});
// A new search or filter replaces the table, so the panel's wine may be gone.
// (The results reloading themselves after a panel action keeps it open.)
document.addEventListener("htmx:beforeRequest", (event) => {
  if (event.detail.target?.id === "results" && event.detail.elt.id !== "results") closePanel();
});

// Cancel on an inline form (Add bottles or edit a lot in a wine's page or
// panel): put the button back. On its own page, go back to the wine.
document.addEventListener("click", (event) => {
  const cancel = event.target.closest?.("[data-cancel-form]");
  if (!cancel) return;
  const slot = cancel.closest("#add-bottles");
  if (slot) slot.replaceChildren();
  else history.back();
});

// Locations: close a rack's "Found one here" panel.
document.addEventListener("click", (event) => {
  const close = event.target.closest?.("[data-close-picker]");
  if (close) close.closest(".found-picker").parentElement.replaceChildren();
});

// --- drop-down fields --------------------------------------------------------------
// <input data-combo="dl-producers">: a pick-list of the values in that
// <datalist> (filled by the server, or swapped by page code such as the regions
// of a country), narrowed as you type, ignoring case and accents, with a last
// row "Add …" when what's typed is new. Typing anything stays allowed. Not the
// browser's own datalist UI: Safari on iPhone and iPad only shows that as small
// chips above the keyboard.
//
// data-combo-strict (the country): only the list's values. No "Add …" row;
// an option's data-aliases ("usa|us") match too; leaving the field turns what's
// typed into the list's spelling, or marks it invalid so the form won't send.
// New values are added elsewhere (the attribute's value is that page).

const foldText = (text) => text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().trim();
// Strict lists also ignore dots and extra spaces ("U.S.A." is "usa"), as the server does.
const strictKey = (text) => foldText(text).replaceAll(".", "").replace(/\s+/g, " ");
const COMBO_MAX = 60;  // rows shown at once; typing narrows the rest

const combo = { input: null, list: null, items: [], active: -1 };

function comboOptions(input) {
  const source = document.getElementById(input.dataset.combo);
  if (!source) return [];
  return [...source.options].filter((o) => o.value).map((o) => ({
    value: o.value,
    aliases: o.dataset.aliases ? o.dataset.aliases.split("|") : [],
  }));
}

/** Options matching what's typed: starting with it first, then containing it.
 *  An alias counts only when it starts with what's typed ("us" → United States). */
function comboMatches(input) {
  const strict = "comboStrict" in input.dataset;
  const key = strict ? strictKey : foldText;
  const query = key(input.value);
  const all = comboOptions(input);
  if (!query) return { items: all.map((o) => o.value), exact: false };
  const starts = [], contains = [];
  let exact = false;
  for (const { value, aliases } of all) {
    const folded = key(value);
    const aliasStarts = aliases.some((a) => a.startsWith(query));
    if (folded === query || aliases.includes(query)) exact = true;
    if (folded.startsWith(query) || aliasStarts) starts.push(value);
    else if (folded.includes(query)) contains.push(value);
  }
  return { items: [...starts, ...contains], exact };
}

/** A strict field's value as the list spells it, or null if it isn't on it. */
function comboResolve(input) {
  const query = strictKey(input.value);
  const found = comboOptions(input).find(
    ({ value, aliases }) => strictKey(value) === query || aliases.includes(query));
  return found ? found.value : null;
}

const STRICT_INVALID = "Pick a country from the list. New ones are added under Settings → Countries.";

function comboSettle(input) {
  if (!input.value.trim()) {
    input.setCustomValidity("");
    return;
  }
  const value = comboResolve(input);
  input.setCustomValidity(value === null ? STRICT_INVALID : "");
  if (value !== null && value !== input.value) {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }
}

function comboClose() {
  if (!combo.input) return;
  combo.input.setAttribute("aria-expanded", "false");
  combo.input.removeAttribute("aria-activedescendant");
  combo.list?.remove();
  combo.input = combo.list = null;
  combo.items = [];
  combo.active = -1;
}

function comboRender(input) {
  const { items, exact } = comboMatches(input);
  const typed = input.value.trim();
  const strict = "comboStrict" in input.dataset;
  combo.items = items.slice(0, COMBO_MAX).map((value) => ({ value, add: false }));
  if (typed && !exact && !strict) combo.items.push({ value: typed, add: true });
  // Nothing matches on a strict list: say so (a note, not a choice).
  if (strict && typed && !combo.items.length) combo.items.push({ value: typed, none: true });
  if (!combo.items.length) {
    comboClose();
    return;
  }
  if (combo.input !== input) {
    comboClose();
    combo.input = input;
    combo.list = document.createElement("ul");
    combo.list.className = "combo-list";
    combo.list.id = `${input.id || "combo"}-list`;
    combo.list.setAttribute("role", "listbox");
    // Absolutely placed under the input, inside its own container (which
    // .combo-host makes the positioning parent), so it scrolls with the form.
    const host = input.parentElement;
    host.classList.add("combo-host");
    host.append(combo.list);
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", combo.list.id);
  }
  combo.list.style.left = `${input.offsetLeft}px`;
  combo.list.style.top = `${input.offsetTop + input.offsetHeight + 2}px`;
  combo.list.style.width = `${input.offsetWidth}px`;
  combo.active = -1;
  combo.list.replaceChildren(...combo.items.map((item, i) => {
    const li = document.createElement("li");
    li.id = `${combo.list.id}-${i}`;
    li.setAttribute("role", "option");
    li.dataset.index = i;
    if (item.add) {
      li.className = "combo-add";
      li.textContent = `Add “${item.value}”`;
    } else if (item.none) {
      li.className = "combo-none";
      li.removeAttribute("role");
      li.textContent = `“${item.value}” isn't on the list. Add new ones under Settings → Countries.`;
    } else {
      li.textContent = item.value;
    }
    return li;
  }));
  input.setAttribute("aria-expanded", "true");
  // Strict: the best match is ready for Enter.
  if (strict && typed && !combo.items[0].none) comboHighlight(0);
}

function comboHighlight(index) {
  combo.active = index;
  [...combo.list.children].forEach((li, i) => li.classList.toggle("active", i === index));
  const li = combo.list.children[index];
  if (li) {
    combo.input.setAttribute("aria-activedescendant", li.id);
    li.scrollIntoView({ block: "nearest" });
  }
}

function comboPick(index) {
  const input = combo.input;
  const item = combo.items[index];
  comboClose();
  if (!input || !item || item.none) return;
  input.value = item.value;
  // Page code listens for these (regions follow the country, wine names
  // follow the producer, the "you already have this" hint).
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

document.addEventListener("focusin", (event) => {
  const input = event.target.closest?.("input[data-combo]");
  if (input && !input.disabled) comboRender(input);
});
document.addEventListener("click", (event) => {
  const input = event.target.closest?.("input[data-combo]");
  if (input && !input.disabled && combo.input !== input) comboRender(input);
});
document.addEventListener("input", (event) => {
  const input = event.target.closest?.("input[data-combo]");
  if (input && "comboStrict" in input.dataset) input.setCustomValidity("");
  if (input && event.isTrusted) comboRender(input);
});
document.addEventListener("focusout", (event) => {
  if (event.target === combo.input) comboClose();
  if (event.target.matches?.("input[data-combo-strict]")) comboSettle(event.target);
});
// Choosing a row mustn't take the focus from the input (that would close the
// list before the click lands).
document.addEventListener("pointerdown", (event) => {
  if (event.target.closest?.(".combo-list")) event.preventDefault();
});
document.addEventListener("click", (event) => {
  if (event.target.closest?.(".combo-list .combo-none")) event.preventDefault();  // see below
  const li = event.target.closest?.(".combo-list [role=option]");
  if (!li) return;
  // The list sits inside the field's <label>: without this the label would
  // pass the click on to the input, which opens the list again.
  event.preventDefault();
  comboPick(Number(li.dataset.index));
});
// Capture phase: an open list gets ↑/↓/Enter/Escape before the page's own keys
// (Escape would otherwise also close the Cellar's side panel).
document.addEventListener("keydown", (event) => {
  if (!combo.input || event.target !== combo.input) return;
  const last = combo.items.length - 1;
  if (event.key === "ArrowDown") {
    comboHighlight(combo.active >= last ? 0 : combo.active + 1);
  } else if (event.key === "ArrowUp") {
    comboHighlight(combo.active <= 0 ? last : combo.active - 1);
  } else if (event.key === "Enter" && combo.active >= 0) {
    comboPick(combo.active);  // picks instead of submitting the form
  } else if (event.key === "Escape") {
    comboClose();
  } else {
    if (event.key === "Tab") comboClose();
    return;
  }
  event.preventDefault();
  event.stopPropagation();
}, true);
// The form being replaced (htmx) takes the list with it. Other swaps (the
// "you already have this" hint under the producer) leave it open.
document.addEventListener("htmx:beforeSwap", (event) => {
  if (combo.input && event.detail.target?.contains(combo.input)) comboClose();
});
