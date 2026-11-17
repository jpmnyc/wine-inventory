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
