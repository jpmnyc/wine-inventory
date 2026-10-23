"""Barcode → product lookup: own cellar first, then cache, then an external provider.

Hit rates are low for boutique wines (DESIGN.md "Data Entry Flows"); this only
prefills producer/name for the user to correct.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from wine.models import BarcodeCache, Wine
from wine.validation import ValidationError

log = logging.getLogger(__name__)

GTIN_LENGTHS = (8, 12, 13, 14)  # EAN-8, UPC-A, EAN-13, GTIN-14
HIT_TTL = timedelta(days=180)
MISS_TTL = timedelta(days=30)  # products get added to databases over time
TIMEOUT_S = 5


class ProviderError(RuntimeError):
    """The external service failed (network, rate limit, bad response). Not cached."""


@dataclass(frozen=True)
class Product:
    producer: str | None
    name: str | None
    raw: dict[str, Any] = field(default_factory=dict)


class BarcodeProvider(Protocol):
    name: str

    def lookup(self, gtin: str) -> Product | None:
        """Product for a 14-digit GTIN, None if unknown; ProviderError on failure."""


# --- GTIN handling -----------------------------------------------------------------


def check_digit_ok(code: str) -> bool:
    """GS1 mod-10: weights 3,1,3,... from the digit left of the check digit."""
    body, check = code[:-1], int(code[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def normalize_gtin(raw: str) -> str:
    """Validate a scanned code and return it as a 14-digit GTIN."""
    code = "".join(ch for ch in raw if ch not in " -")
    if not code:
        raise ValidationError("barcode", "is required")
    if not code.isdigit():
        raise ValidationError("barcode", "must contain digits only")
    if len(code) not in GTIN_LENGTHS:
        raise ValidationError("barcode", "must be 8, 12, 13 or 14 digits (EAN/UPC)")
    if not check_digit_ok(code):
        raise ValidationError("barcode", "check digit doesn't match (misread scan?)")
    return code.zfill(14)


def gtin_variants(gtin14: str) -> list[str]:
    """Every length the same product might have been saved under (UPC-A vs EAN-13...)."""
    core = gtin14.lstrip("0") or "0"
    return [core.zfill(n) for n in GTIN_LENGTHS if len(core) <= n]


# --- provider: UPCitemdb free trial ---------------------------------------------------


class UpcItemDb:
    """https://www.upcitemdb.com/ trial API: no key, ~100 lookups/day."""

    name = "upcitemdb"
    url = "https://api.upcitemdb.com/prod/trial/lookup"

    def lookup(self, gtin: str) -> Product | None:
        query = urllib.parse.urlencode({"upc": gtin.lstrip("0").zfill(12)})
        request = urllib.request.Request(
            f"{self.url}?{query}",
            headers={"Accept": "application/json", "User-Agent": "wine-inventory/0.1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as resp:
                body = json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise ProviderError(f"{self.name} returned HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ProviderError(f"{self.name} unreachable: {exc}") from None

        if body.get("code") != "OK":
            raise ProviderError(f"{self.name} error: {body.get('code')}")
        items = body.get("items") or []
        if not items:
            return None
        item = items[0]
        return Product(
            producer=(item.get("brand") or "").strip() or None,
            name=(item.get("title") or "").strip() or None,
            raw=item,
        )


# --- lookup ------------------------------------------------------------------------


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _wine_ref(w: Wine) -> dict[str, Any]:
    return {"id": w.id, "producer": w.producer, "wine_name": w.wine_name, "vintage": w.vintage}


def lookup_barcode(
    session: Session, raw_code: str, provider: BarcodeProvider, now: datetime | None = None
) -> dict[str, Any]:
    now = now or _utcnow()
    gtin = normalize_gtin(raw_code)
    result: dict[str, Any] = {
        "gtin": gtin,
        "existing_wines": [],
        "found": False,
        "producer": None,
        "name": None,
        "source": None,
        "raw": None,
    }

    # 1. Already in the cellar (any vintage sharing the code): no external call.
    existing = list(
        session.scalars(
            select(Wine)
            .where(Wine.barcode.in_(gtin_variants(gtin)))
            .order_by(Wine.vintage.desc().nulls_last(), Wine.id.desc())
        )
    )
    if existing:
        newest = existing[0]
        result.update(
            existing_wines=[_wine_ref(w) for w in existing],
            found=True,
            producer=newest.producer,
            name=newest.wine_name,
            source="cellar",
        )
        return result

    # 2. Cached answer (hit or miss) that hasn't expired.
    cached = session.get(BarcodeCache, gtin)
    if cached is not None:
        ttl = HIT_TTL if cached.found else MISS_TTL
        if now - cached.fetched_at < ttl:
            result.update(
                found=cached.found,
                producer=cached.producer,
                name=cached.name,
                source="cache",
                raw=cached.raw,
            )
            return result

    # 3. Ask the provider; ProviderError propagates (and nothing is cached).
    product = provider.lookup(gtin)
    entry = cached or BarcodeCache(gtin=gtin)
    entry.found = product is not None
    entry.producer = product.producer if product else None
    entry.name = product.name if product else None
    entry.raw = product.raw if product else None
    entry.source = provider.name
    entry.fetched_at = now
    session.add(entry)
    session.commit()
    result.update(
        found=entry.found,
        producer=entry.producer,
        name=entry.name,
        source=provider.name,
        raw=entry.raw,
    )
    return result
