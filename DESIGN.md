# Wine Inventory App — Design

Status: **Draft, pending review.** Not yet implemented.

## Goals

Personal wine inventory tracker: what's in the cellar, where it's stored, when to
drink it, and what it's worth. Mobile-friendly web app self-hosted on a home
Synology DS225+ NAS (target cost: $0/month), reachable by household devices
over Tailscale.

## Platform & Hosting

- **Platform:** Mobile-friendly web app (not a native app).
- **Host:** Synology **DS225+** (DSM 7.2, Intel Celeron J4125, 2 GB RAM
  stock — expandable), running the app in **Container Manager** (Docker).
  - Defined as a Container Manager *Project* (`compose.yaml`) with
    `restart: unless-stopped`, so it comes back after reboots and DSM updates.
  - App image: `python:3.12-slim` + Tesseract (`apt`), served by `gunicorn`
    (2 workers).
  - SQLite database and uploaded photos on a bind-mounted shared folder:
    `/volume1/WineInventory/data` → `/data` in the container (`/data/wine.db`,
    `/data/uploads/`). Nothing stateful lives inside the container.
  - No UPS. Power-loss risk is handled in software (see Backup & Integrity):
    losing the last few minutes of edits is acceptable; a corrupt database is not.
- **Network access:** **Tailscale**, as a sidecar container
  (`tailscale/tailscale` image) in the same Compose project. The app container
  uses `network_mode: service:tailscale`, so it is reachable only on the
  tailnet, at its own name (e.g. `https://wine.<tailnet>.ts.net`).
  - `TS_SERVE_CONFIG` has Tailscale terminate HTTPS with an automatic `*.ts.net`
    certificate and proxy to gunicorn. HTTPS is required for camera access in
    the barcode scanner.
  - Sidecar state is persisted in a bind mount (`/volume1/WineInventory/tailscale`)
    and joined with a reusable, tagged auth key; userspace networking
    (`TS_USERSPACE=true`) avoids needing `/dev/net/tun` on DSM.
  - No ports forwarded on the home router; nothing exposed to the public internet.
- **Custom domain (optional, not required):** an owned domain can provide a
  friendlier name.
  - Preferred: registrar URL forwarding `wine.<domain>` →
    `https://wine.<tailnet>.ts.net`. The target still only resolves/works on
    tailnet devices. Some registrars only forward `http://` reliably — test both.
  - Heavier alternative: a public DNS A record pointing `wine.<domain>` at the
    node's Tailscale 100.x IP, with a Caddy container issuing a Let's Encrypt
    cert via DNS-01 (DNS provider API token) instead of `tailscale serve`.
    Only worth it if the custom name must stay in the address bar.
- **Household access:** Every phone/iPad/laptop that uses the app runs the
  Tailscale app. Tailscale's free Personal plan currently allows up to 3 users;
  for more people, either share the `wine` node with family members' own free
  tailnets (node sharing) or sign household devices into one shared household
  account. Verify current plan limits at setup.
- **Alternatives considered:**
  - *Google Cloud e2-micro free-tier VM*: ~$0 and independent of home power/
    internet, but one more server to patch and data lives off-premises.
  - *Cloud Run + Litestream→Cloud Storage*: ~$0, scale-to-zero, but cold starts
    and photos must move to object storage.
  - *Cloud SQL*: rejected — billed per hour even when idle.
  - *Always-on MacBook*: original plan, dropped — the hardware stopped working.
  - The app writes state only to the DB file and the uploads directory, so a
    later move to any of these remains straightforward.

## Tech Stack

- **Backend:** Python + Flask, served by gunicorn. Business logic lives in a
  `services/` layer exposed as a JSON API under `/api/v1` (built first — see
  `TASKS.md`); Jinja2 server-rendered pages are added later on top of the same
  services.
- **Database:** SQLite via SQLAlchemy ORM, `journal_mode=WAL`,
  `synchronous=NORMAL` (a power cut may drop the last committed transactions
  but does not corrupt the file).
- **Frontend:** Vanilla JS + CSS, no SPA framework. A vendored (not CDN-loaded)
  JS barcode-scanning library for camera-based scanning. Photos resized
  client-side (~1600px long edge, JPEG) before upload.
- **OCR:** Local `pytesseract` (Tesseract in the container image) — free,
  offline, no cloud dependency.
- **Email:** `smtplib` over port 587 (STARTTLS) with an app-specific password,
  for the weekly alert digest.
- **Deployment:** On the NAS:
  1. Container Manager project: `app` + `tailscale` containers (always running).
  2. DSM Task Scheduler (root) runs maintenance commands inside the app
     container via `docker exec`:
     - hourly: `python -m wine.backup` (see Backup & Integrity);
     - weekly: `python -m wine.alerts` (email digest).
  - Updates: build the new image (locally or on the NAS), then rebuild the
    project in Container Manager; the bind-mounted data is untouched.
- **Secrets:** Password hash, SMTP credentials, and the Tailscale auth key in
  an `.env` file in `/volume1/WineInventory/config/` (permissions restricted to
  the admin user), referenced by `compose.yaml` — never committed.

## Data Model

### `varietals`
Predefined grape list (Merlot, Chardonnay, Cabernet Sauvignon, etc.), seeded
with common grapes. User can add new ones via the UI.
- `id`, `name`

### `wines`
The catalog entry for a specific wine + vintage (not a physical bottle count).
- `id`
- `producer`
- `wine_name` (cuvée/label name, optional)
- `vintage` (year, nullable = non-vintage)
- `wine_type` (red / white / rosé / sparkling / dessert / fortified)
- `region`, `country`
- `abv` (nullable)
- `volume_ml` (default 750)
- `drink_from_year`, `drink_to_year` (nullable)
- `barcode` (nullable)
- `label_photo_path` (nullable)
- `notes` (general notes about the wine, distinct from tasting notes)

### `wine_varietals` (join table, supports blends)
- `wine_id`, `varietal_id`, `percentage` (nullable)

### `storage_units`
User-defined fridges/racks, e.g. "SubZero", "WineEnthusiastLeft".
- `id`, `name`

### `bottle_lots`
A purchase batch of a wine — quantity, price, and location can differ per lot
even for the same wine bought at different times.
- `id`, `wine_id` (FK)
- `quantity` (on hand)
- `purchase_date`, `purchase_price` (per bottle), `purchase_source` (optional)
- `storage_unit_id` (FK), `rack_number`
- `added_at`

### `tasting_events`
Logging a bottle being drunk; decrements the associated lot's quantity.
- `id`, `wine_id` (FK), `bottle_lot_id` (FK, optional)
- `date`
- `rating` (0.0–5.0 in 0.5 steps, 5-star scale)
- `notes` (text)
- `photo_path` (nullable)

### Auth / settings
- Single shared password, stored as a hash in local config (not in the DB).
- Alert email address and SMTP credentials in local config/`.env`.

### Derived values
- Current cellar value = Σ (`bottle_lots.quantity` × `purchase_price`)
- Total bottles on hand = Σ `bottle_lots.quantity`
- "Drink soon" / "past window" flags computed from `vintage` +
  `drink_from_year`/`drink_to_year` vs. the current year.

## Pages

- **Dashboard** (`/`) — totals, drink-soon alerts, recently added.
- **Inventory** (`/wines`) — browse/search/filter by type, region, varietal,
  storage unit, vintage.
- **Wine detail** (`/wines/<id>`) — full info, all lots (quantities +
  locations), tasting history, drink-window status, "log a tasting" / "add
  more" actions.
- **Add Wine** (`/wines/new`) — manual form; also the landing point for the
  barcode and OCR flows below (they prefill this same form).
- **Scan Barcode** (`/scan/barcode`) — camera scan → UPC lookup → prefill.
- **Scan Label** (`/scan/label`) — photo capture/upload → OCR → prefill +
  raw text shown for manual copy-in.
- **Log a Tasting** (`/wines/<id>/taste`) — decrement a lot, add rating/notes/photo.
- **Storage Units** (`/storage`) — manage fridge/rack names.
- **Varietals** (`/varietals`) — manage the grape list.
- **Settings** (`/settings`) — password, alert email, "download backup".

## Data Entry Flows

- **Manual:** standard form.
- **Barcode:** client-side JS reads the barcode via camera → UPC sent to
  backend → best-effort lookup against a free UPC/product database to prefill
  producer/name → user completes the rest manually. Expect low hit rates for
  boutique/small-production wines; better for large retail brands.
- **Label photo/OCR:** capture or upload a label photo → local Tesseract OCR
  extracts raw text → shown next to the photo so the user can copy relevant
  details into the form; a regex heuristic guesses the vintage year from the
  extracted text.

## Text, Unicode & Search

Wine names are full of accents and non-English letters (Château, Côte-Rôtie,
Grüner Veltliner, López de Heredia), so text is Unicode end to end, and
search must not require typing them exactly.

- **Stored as entered:** every text field keeps the user's original
  spelling, accents and capitalization (UTF-8 in SQLite). Only surrounding and
  repeated whitespace is normalized.
- **Returned as entered:** API responses send the characters themselves
  (`"Château"`, not `"Ch\u00e2teau"`).
- **Search ignores case and accents:** "chateau", "CHATEAU" and "Château"
  all find "Château Montrose"; "lopez" finds "López". Applies to inventory
  search (`q`), country/region filters, and the varietal and storage-unit
  name search.
  - Implemented with a `fold()` function registered on every SQLite
    connection: Unicode NFKD decomposition, combining marks dropped, then
    `str.casefold()`. SQLite's built-in `LIKE`/`NOCASE` fold only ASCII, so
    they can't be relied on for this.
- **Duplicate names** (varietals, storage units) are compared ignoring case
  across all of Unicode ("GRÜNER VELTLINER" duplicates "Grüner Veltliner"),
  but accents still count: "Rose" and "Rosé" are different names.
- **Sorting** is case-insensitive; accented letters sort by SQLite's default
  ordering (fine at this scale; locale-aware collation is out of scope).

## Backup & Integrity

Because the app now runs on the NAS, the separate read-only remote snapshot is
no longer needed — household devices reach the live app over Tailscale.

Goal: survive power cuts and disk problems without a UPS. Losing a few recent
transactions is acceptable; running on (or silently backing up) a corrupt
database is not.

### Backup copies (`python -m wine.backup`, hourly)
1. Skip if nothing changed since the last backup (compare SQLite
   `PRAGMA data_version` / file mtime against the last manifest entry).
2. Write a consistent copy with SQLite's online backup API to
   `/data/backups/wine-YYYYMMDD-HHMM.db` (copying the live file directly can
   capture a half-written state).
3. Run `PRAGMA integrity_check` on the copy. If it fails, delete the copy, log
   it, and email an alert — never keep a bad backup.
4. Compute the copy's SHA-256 and append `{file, sha256, created_at,
   integrity: ok}` to `/data/backups/manifest.json`.
5. Hash any new or changed photos in `/data/uploads/` into the same manifest.
6. Prune: keep 48 hourly, 30 daily, 12 monthly copies.

### Startup verification (container entrypoint, before gunicorn starts)
1. Run `PRAGMA quick_check` on `/data/wine.db` (the DB is small, so this takes
   well under a second; `integrity_check` is fine too).
2. **If it passes:** start the app.
3. **If it fails:**
   - Move the bad file aside as `wine.db.corrupt-<timestamp>` (plus its
     `-wal`/`-shm` files); never delete it.
   - Walk backups newest → oldest; pick the first whose SHA-256 matches the
     manifest *and* that passes `integrity_check`.
   - Copy it into place as `wine.db`, start the app, and email an alert saying
     which backup was restored and its timestamp (i.e. how much was lost).
   - If no backup passes, don't start — show a maintenance page and email an alert.
4. Log the result of every check to `/data/logs/integrity.log`.

### Periodic verification (weekly, with the alert digest)
- Re-hash every backup and photo against the manifest and run
  `integrity_check` on the newest backup; email any mismatch. This catches
  bit rot in the backups themselves before they're needed.

### Storage-level protection
- Create the `WineInventory` shared folder with Btrfs **data checksum**
  enabled, so DSM detects (and on a redundant volume repairs) silent disk
  corruption; schedule monthly **Data Scrubbing** in Storage Manager.
- Snapshot Replication: daily snapshots of the shared folder, to undo mistakes
  such as accidental deletes.
- Off-site copy: Hyper Backup of the shared folder (DB, backups, manifest,
  photos) to a destination outside the NAS (a USB drive kept elsewhere, or a
  cloud target). Hyper Backup has its own integrity check; schedule it monthly.
- On demand: Settings page has a "Download backup" button returning a zip of a
  fresh, integrity-checked DB copy plus photos, behind the normal login.

## Alerts

Weekly email digest (DSM Task Scheduler → `docker exec … python -m wine.alerts`) listing wines entering
or past their drink window.

## Access Control

- Primary network boundary is the Tailscale tailnet: only enrolled household
  devices can reach the app at all.
- Single shared password gates the live app (login page + session cookie).
- Session cookie flagged `Secure`, `HttpOnly`, `SameSite=Lax`; CSRF protection
  on forms (Flask-WTF).
- Login attempts rate-limited (Flask-Limiter) — cheap insurance if the app is
  ever exposed more widely.
- Tailscale ACLs restrict tailnet access to the `wine` node's HTTPS port only
  (not DSM's admin UI), so sharing the app doesn't share the NAS.

## Explicitly Out of Scope (for now)

- Public internet access (no port forwarding / reverse proxy).
- Static read-only snapshot export (superseded by Tailscale access to the live app).
- Live market value/pricing lookups (would require a paid wine pricing API).
- Multi-user accounts.
- Native mobile app.
- Full automated NLP label-parsing (OCR gives raw text only; user
  reviews/copies into fields).

## Open Questions for Review

- SMTP provider for alert emails (iCloud Mail vs. Gmail app password vs. other) — decide during implementation.
- Tailscale household setup: number of users vs. free-plan limit → shared
  account or node sharing.
- Off-site Hyper Backup destination (USB drive vs. which cloud provider/tier).
- Whether to add a RAM upgrade to the DS225+ if other containers/packages
  compete for the stock 2 GB.
- Specific UPC lookup API to use (e.g. UPCitemdb) — needs testing for free-tier limits during implementation.
- Exact seed list of varietals to pre-populate.