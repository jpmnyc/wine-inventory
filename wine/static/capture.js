// Capture on the phone (phone_capture.html): the photo is resized here and, when
// asked for, its barcode read (vendored zxing-wasm, ~1 MB, loaded the first time).
// Both ride along with the form; the server never waits on either.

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

let photo = null;  // { original, resized } for the chosen photo, to read the barcode from later

async function onPhotoChosen(input) {
  const original = input.files[0];
  if (!original) return;
  const status = $("capture-status");
  busy(true);
  status.textContent = "Preparing the photo…";
  $("capture-barcode").value = "";
  photo = null;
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
    photo = { original, resized };
    status.textContent = "";
  } finally {
    busy(false);
  }
  if ($("capture-read-barcode")?.checked) await scanPhoto();
}

/** Read the chosen photo's barcode into the form (opt-in: it's slow on a bad connection). */
async function scanPhoto() {
  const status = $("capture-status");
  $("capture-barcode").value = "";
  if (!photo) return;
  const { original, resized } = photo;
  busy(true);
  status.textContent = "Looking for a barcode…";
  try {
    let code = null;
    try {
      // The resized photo usually does; a small barcode may need the full one.
      code = await readBarcode(resized ?? original);
      if (!code && resized) code = await readBarcode(original);
    } catch {
      // No barcode reader (old browser, or the library didn't load): fine, it's optional.
    }
    // Another photo was taken, or the box unticked, meanwhile.
    if (photo?.original !== original || !$("capture-read-barcode")?.checked) return;
    $("capture-barcode").value = code ?? "";
    status.textContent = code ? `Barcode ${code} read.` : "No barcode in the photo; that's fine.";
  } finally {
    busy(false);
  }
}

$("capture-read-barcode")?.addEventListener("change", (event) => {
  if (event.target.checked) {
    scanPhoto();
  } else {
    $("capture-barcode").value = "";
    $("capture-status").textContent = "";
  }
});

$("capture-photo")?.addEventListener("change", (event) => onPhotoChosen(event.target));

// Bottles: − and + buttons around the number, never below one.
document.addEventListener("click", (event) => {
  const step = event.target.closest?.("[data-step]");
  if (!step) return;
  const input = $("f-quantity");
  const n = (parseInt(input.value, 10) || 1) + Number(step.dataset.step);
  input.value = Math.max(1, Math.min(9999, n));
});
