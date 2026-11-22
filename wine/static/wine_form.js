// Add / edit wine (wine_form.html): label photo (resized here, read by OCR),
// barcode lookup, and the grape rows. The photo itself is sent with the form.

import { api, ApiError, resizePhoto } from "./app.js";

const $ = (id) => document.getElementById(id);
const field = (name) => document.querySelector(`#wine-form [name="${name}"]`);

/** Fill a form field only if it's still empty: never overwrite what was typed. */
function fillIfEmpty(name, value) {
  const input = field(name);
  if (input && value != null && value !== "" && !input.value.trim()) {
    input.value = value;
    input.dispatchEvent(new Event("change", { bubbles: true }));  // refreshes the duplicate hint
  }
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

// --- label photo ------------------------------------------------------------------------

async function onPhotoChosen(input) {
  const original = input.files[0];
  if (!original) return;
  const status = $("photo-status");
  status.textContent = "Preparing the photo…";
  const resized = await resizePhoto(original);
  const photo = resized ?? original;
  if (resized) {
    // Send the small version with the form instead of the original.
    const files = new DataTransfer();
    files.items.add(resized);
    input.files = files.files;
  }
  const preview = $("photo-preview");
  if (resized) {
    preview.src = URL.createObjectURL(resized);
    preview.hidden = false;
    $("current-photo")?.setAttribute("hidden", "");
  }
  status.textContent = "Reading the label…";
  await readLabel(photo);
}

async function readLabel(photo) {
  const status = $("photo-status");
  const form = new FormData();
  form.append("photo", photo);
  try {
    const result = await api("POST", "/ocr/label", { form });
    $("ocr-text").textContent = result.text || "(no text found)";
    $("ocr").hidden = false;
    const guess = $("vintage-guess");
    guess.hidden = !result.vintage_guess;
    if (result.vintage_guess) {
      guess.querySelector("strong").textContent = result.vintage_guess;
      $("use-vintage").onclick = () => {
        field("vintage").value = result.vintage_guess;
        field("vintage").dispatchEvent(new Event("change", { bubbles: true }));
      };
    }
    status.textContent = "The photo is saved with the wine.";
  } catch (error) {
    const reason = error instanceof ApiError ? error.message : "The label couldn't be read.";
    status.textContent = `${reason} The photo is still saved with the wine.`;
  }
}

// --- barcode -------------------------------------------------------------------------------

async function lookUpBarcode() {
  const code = $("barcode-lookup").value.trim();
  const out = $("barcode-result");
  if (!code) {
    out.textContent = "Type the barcode digits first.";
    return;
  }
  out.textContent = "Looking it up…";
  let result;
  try {
    result = await api("GET", `/barcode/${encodeURIComponent(code)}`);
  } catch (error) {
    const fields = error instanceof ApiError ? error.details?.fields : null;
    out.textContent = fields?.barcode ? `That barcode ${fields.barcode}.` : error.message;
    return;
  }
  field("barcode").value = result.gtin.replace(/^0+(?=\d{12})/, "");  // EAN-13 / UPC-A as printed
  if (result.existing_wines.length) {
    out.innerHTML = "<p>Already in the cellar:</p><ul>" + result.existing_wines.map((w) =>
      `<li><a href="/wines/${w.id}" target="_blank" rel="noopener"><strong>${escapeHtml(w.producer)}</strong>
       ${escapeHtml(w.wine_name)} ${w.vintage ?? "NV"}</a></li>`).join("") +
      "</ul><p class=\"muted\">Producer and name are filled in from the newest; check the vintage.</p>";
  } else if (result.found) {
    out.innerHTML = `<p>Found: <strong>${escapeHtml(result.producer)}</strong> ${escapeHtml(result.name)}.
      Filled into empty fields; check them, product databases are often rough.</p>`;
  } else {
    out.textContent = "Not in the product database. Fill in the details by hand; the barcode is saved with the wine.";
  }
  fillIfEmpty("producer", result.producer);
  fillIfEmpty("wine_name", result.name);
}

// --- region follows the country, wine name the producer ------------------------------

/** Like the server's fold(): ignore case and accents. */
const fold = (text) => text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().trim();

/** Region is only open once there's a country, and suggests that country's
 *  regions (none for a country not used yet). */
function showRegionsFor(country) {
  const byCountry = JSON.parse($("regions-data").textContent);
  const regions = country.trim() ? byCountry[fold(country)] ?? [] : [];
  $("dl-regions").replaceChildren(...regions.map((name) => new Option(name)));
  const region = field("region");
  region.disabled = !country.trim();
  region.placeholder = region.disabled ? "Enter the country first" : "";
}

/** The wine names already used with this producer. */
function showNamesFor(producer) {
  const byProducer = JSON.parse($("names-data").textContent);
  const names = byProducer[fold(producer)] ?? [];
  $("dl-names").replaceChildren(...names.map((name) => new Option(name)));
}

// Delegated: the form is swapped out when it re-renders after an error.
// "change" too: filled by code (a barcode lookup, a drop-down pick) rather than typed.
for (const type of ["input", "change"]) {
  document.addEventListener(type, (event) => {
    if (event.target.id === "f-country") showRegionsFor(event.target.value);
    if (event.target.id === "f-producer") showNamesFor(event.target.value);
  });
}

// --- grape rows --------------------------------------------------------------------------

document.addEventListener("click", (event) => {
  if (event.target.closest("[data-add-row]")) {
    const row = $("blend-row").content.firstElementChild.cloneNode(true);
    $("blend").append(row);
    row.querySelector("input").focus();
  }
  const remove = event.target.closest("[data-remove-row]");
  if (remove) {
    const rows = $("blend").querySelectorAll(".blend-row");
    if (rows.length > 1) remove.closest(".blend-row").remove();
    else rows[0].querySelectorAll("input").forEach((input) => { input.value = ""; });
  }
});

$("photo-input")?.addEventListener("change", (event) => onPhotoChosen(event.target));
$("barcode-button")?.addEventListener("click", lookUpBarcode);
$("barcode-lookup")?.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    lookUpBarcode();
  }
});
