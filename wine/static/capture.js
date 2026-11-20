// Capture on the phone (phone_capture.html): the photo is resized here and its
// barcode read (vendored zxing-wasm, loaded on the first photo). Both ride
// along with the form; the server never waits on either.

import { resizePhoto } from "./app.js";

const ZXING = "./vendor/zxing-wasm-3.1.6/";
const FORMATS = ["EAN13", "EAN8", "UPCA", "UPCE"];  // what's printed on wine bottles

const $ = (id) => document.getElementById(id);

let reader;  // the zxing module, once loaded

async function loadReader() {
  if (!reader) {
    reader = await import(new URL(`${ZXING}es/reader/index.js`, import.meta.url).href);
    reader.prepareZXingModule({
      overrides: {
        // Served from here, not the library's default CDN.
        locateFile: (path, prefix) => (path.endsWith(".wasm")
          ? new URL(`${ZXING}reader/${path}`, import.meta.url).href
          : prefix + path),
      },
    });
  }
  return reader;
}

/** The first EAN/UPC in the image, as its digits, or null. */
async function readBarcode(image) {
  const { readBarcodes } = await loadReader();
  const results = await readBarcodes(image, { formats: FORMATS, tryHarder: true, maxNumberOfSymbols: 1 });
  return results.find((r) => r.isValid)?.text ?? null;
}

/** Save is off while a photo is being prepared, so a half-done one can't be sent. */
function busy(on) {
  for (const button of document.querySelectorAll("#capture-form button[type=submit]")) {
    button.disabled = on;
  }
}

async function onPhotoChosen(input) {
  const original = input.files[0];
  if (!original) return;
  const status = $("capture-status");
  busy(true);
  status.textContent = "Preparing the photo…";
  $("capture-barcode").value = "";
  try {
    const resized = await resizePhoto(original);
    if (resized) {
      // Send the small version with the form instead of the original.
      const files = new DataTransfer();
      files.items.add(resized);
      input.files = files.files;
    }
    const preview = $("capture-preview");
    URL.revokeObjectURL(preview.src);
    preview.src = URL.createObjectURL(resized ?? original);
    preview.hidden = false;
    $("capture-prompt").textContent = "Tap the photo to take it again";

    status.textContent = "Looking for a barcode…";
    let code = null;
    try {
      // The resized photo usually does; a small barcode may need the full one.
      code = await readBarcode(resized ?? original);
      if (!code && resized) code = await readBarcode(original);
    } catch {
      // No barcode reader (old browser, or the library didn't load): fine, it's optional.
    }
    $("capture-barcode").value = code ?? "";
    status.textContent = code ? `Barcode ${code} read.` : "No barcode in the photo; that's fine.";
  } finally {
    busy(false);
  }
}

$("capture-photo")?.addEventListener("change", (event) => onPhotoChosen(event.target));

// Bottles: − and + buttons around the number, never below one.
document.addEventListener("click", (event) => {
  const step = event.target.closest?.("[data-step]");
  if (!step) return;
  const input = $("f-quantity");
  const n = (parseInt(input.value, 10) || 1) + Number(step.dataset.step);
  input.value = Math.max(1, Math.min(9999, n));
});
