"""Label OCR: raw text for the user to copy from, plus a best-effort vintage guess.

OCR runs locally with Tesseract (DESIGN.md "Data Entry Flows"). Parsing is
deliberately shallow — the user reviews the text and fills the form.
"""

import os
import re
from dataclasses import dataclass
from typing import BinaryIO

import pytesseract
from PIL import Image, ImageOps

from wine.services.photos import load_image
from wine.validation import next_year

OCR_TIMEOUT_S = 30
# Tesseract language packs to use, e.g. "eng+fra+deu+ita+spa+por" (the Docker
# image installs these). Defaults to English, which every install has.
DEFAULT_LANGS = "eng"
OCR_MAX_EDGE = 2500  # big enough for small print, small enough to stay fast
OCR_MIN_EDGE = 1000  # upscale tiny images; Tesseract struggles below ~20px glyphs
MIN_VINTAGE = 1900

# Words that sit next to the vintage on labels, across the main wine languages.
_VINTAGE_WORDS = (
    "vintage",
    "millesime",
    "millésime",
    "cosecha",
    "añada",
    "anada",
    "vendemmia",
    "annata",
    "jahrgang",
    "colheita",
    "harvest",
    "récolte",
    "recolte",
)
# Years after these are founding dates, not vintages ("Est. 1952").
_FOUNDING_WORDS = (
    "since",
    "est",
    "established",
    "founded",
    "depuis",
    "fondé",
    "fondée",
    "fondato",
    "seit",
    "desde",
    "dal",
)

# OCR often reads 0 as O/o and 1 as l/I inside numbers ("2O18", "l995").
_YEARISH = re.compile(r"(?<![\w])([12Il][0-9OoIl]{3})(?![\w])")
_DIGIT_FIXES = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1"})


class OCRUnavailable(RuntimeError):
    """Tesseract isn't installed or timed out."""


@dataclass(frozen=True)
class LabelText:
    text: str
    vintage_guess: int | None


def guess_vintage(text: str, *, max_year: int | None = None) -> int | None:
    """Pick the most likely vintage year from OCR text, or None.

    Order of preference: a year right after a vintage word ("Millésime 2015");
    otherwise the most frequent candidate, ties going to the most recent year
    (vintages are usually later than other years on a label). Founding years
    ("Since 1985", "Est. 1952") are ignored.
    """
    max_year = max_year or next_year()
    lowered = text.lower()
    candidates: list[tuple[int, int]] = []  # (year, position)
    for match in _YEARISH.finditer(text):
        year = int(match.group(1).translate(_DIGIT_FIXES))
        if not MIN_VINTAGE <= year <= max_year:
            continue
        before = re.sub(r"[^\w\s]", " ", lowered[max(0, match.start() - 15) : match.start()])
        words = before.split()
        if words and words[-1] in _FOUNDING_WORDS:
            continue
        candidates.append((year, match.start()))
    if not candidates:
        return None

    for year, pos in candidates:
        before = lowered[max(0, pos - 20) : pos]
        if any(word in before for word in _VINTAGE_WORDS):
            return year

    counts: dict[int, int] = {}
    for year, _ in candidates:
        counts[year] = counts.get(year, 0) + 1
    return max(counts, key=lambda y: (counts[y], y))


def _prepare(img: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(img)
    longest = max(gray.size)
    if longest > OCR_MAX_EDGE:
        gray.thumbnail((OCR_MAX_EDGE, OCR_MAX_EDGE), Image.Resampling.LANCZOS)
    elif longest < OCR_MIN_EDGE:
        scale = OCR_MIN_EDGE / longest
        gray = gray.resize(
            (round(gray.width * scale), round(gray.height * scale)), Image.Resampling.LANCZOS
        )
    return ImageOps.autocontrast(gray, cutoff=1)


def _clean(text: str) -> str:
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def ocr_langs() -> str:
    return os.environ.get("OCR_LANGS", "").strip() or DEFAULT_LANGS


def tesseract_available() -> bool:
    try:
        pytesseract.get_tesseract_version()
    except (pytesseract.TesseractNotFoundError, OSError):
        return False
    return True


def read_label(stream: BinaryIO) -> LabelText:
    img = _prepare(load_image(stream))
    try:
        # psm 11: sparse text — labels are scattered words, not paragraphs.
        raw = pytesseract.image_to_string(
            img, lang=ocr_langs(), config="--psm 11", timeout=OCR_TIMEOUT_S
        )
    except pytesseract.TesseractNotFoundError:
        raise OCRUnavailable("Tesseract is not installed on the server.") from None
    except RuntimeError as exc:  # pytesseract signals its timeout this way
        if "timeout" in str(exc).lower():
            raise OCRUnavailable("OCR took too long; try a closer, sharper photo.") from None
        raise
    text = _clean(raw)
    return LabelText(text=text, vintage_guess=guess_vintage(text))
