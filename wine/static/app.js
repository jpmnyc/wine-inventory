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
