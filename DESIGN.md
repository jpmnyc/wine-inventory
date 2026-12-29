# Wine Inventory App — Design

Status: backend and JSON API built and deployed (tasks 0.1–8.3). UI designed
(see "User Interface"), not yet built: tasks in Phases 9–10 of `TASKS.md`.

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
- **Frontend:** Jinja + htmx (server-rendered fragments) + plain CSS, no SPA
  framework; vanilla JS only for camera, upload and barcode work. Vendored
  (not CDN-loaded) htmx and JS barcode-scanning library. Photos resized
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

### `countries`
The countries a wine can be from, starting with the twelve biggest wine
producers plus any already used. The wine form only
offers these (typing "USA" finds United States); new ones are added under
Settings → Countries, and renaming one renames it on its wines.
- `id`, `name`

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
- `country` (required; a name from `countries`), `region` (optional; a region belongs to a country)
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
- `unaccounted_qty` (default 0), `unaccounted_since` (nullable): bottles of
  this lot that a stock count couldn't find and that are still being looked
  for. Not included in `quantity` (on the shelf).

### `tasting_events`
Logging a bottle being drunk; decrements the associated lot's quantity.
- `id`, `wine_id` (FK), `bottle_lot_id` (FK, optional)
- `date` (nullable: a bottle found missing during a count and marked "drunk"
  has no known date)
- `rating` (0.0–5.0 in 0.5 steps, 5-star scale)
- `notes` (text)
- `photo_path` (nullable)

### `captures` (the Inbox)
A bottle (or several of the same) snapped on the phone, waiting to be turned
into a wine + lot on the laptop. Kept out of `wines` so half-entered rows never
need relaxed validation or filtering out of queries, the dashboard and alerts.
- `id`, `photo_path` (nullable: a capture added by hand during a count has none)
- `barcode` (nullable; 14-digit GTIN), `ocr_text` + `vintage_guess`
  (nullable; filled in and cached the first time the capture is opened for
  processing, not at capture time)
- `quantity` (default 1), `storage_unit_id` (nullable; cleared if the unit is
  deleted), `rack_number` (nullable)
- `producer`, `wine_name`, `vintage` (nullable; typed when adding a new wine
  during a count)
- `note` (free text, e.g. "Chambers St, $29"), `captured_at`

Processing creates the wine (or picks an existing one) and the lot in one
transaction, keeps the photo as the label photo, and deletes the capture.

### Stock counts
A count is a saved draft laid over the inventory: changes are recorded as they
are made (from any device), and applied to the lots only when the count is
finished. At most one count is open at a time.
- `counts`: `id`, `started_at`, `finished_at` (null while open), `is_open`
  (TRUE while open, NULL once finished; UNIQUE, so at most one is open).
- `count_changes`: `id`, `count_id`, `kind` (`missing` | `extra` | `placed`),
  `lot_id`, `storage_unit_id` + `rack_number` (for `placed`), `quantity`,
  `is_new_bottle` (a `placed` bottle not on record anywhere).
  - `missing`: bottles not on their recorded rack → "Not found yet".
  - `extra`: more bottles on a lot's rack than recorded.
  - `placed`: a bottle found on another rack (or unit); taken from that lot's
    not-found bottles, or a new bottle if `is_new_bottle`.
- `count_racks`: `count_id`, `storage_unit_id`, `rack_number` — racks ticked
  "Counted".

Changes are stored as differences, not absolute counts, so a bottle opened on
the phone in the middle of a count still combines correctly when it finishes.
Finishing applies everything in one transaction; each bottle still not found
is resolved as **keep looking** (moves to the lot's `unaccounted_qty`),
**drunk** (a tasting with no date or rating, linked to the lot), or **gone**
(gift, breakage, sale: just removed).

### Auth / settings
- Single shared password, stored as a hash in local config (not in the DB).
- Alert email address and SMTP credentials in local config/`.env`.

### Derived values
- Current cellar value = Σ (`bottle_lots.quantity` × `purchase_price`)
- Total bottles on hand = Σ `bottle_lots.quantity` (shown alongside bottles in
  the Inbox and bottles not found yet, which are counted separately)
- "Drink soon" / "past window" flags computed from `vintage` +
  `drink_from_year`/`drink_to_year` vs. the current year.

## User Interface

Mockups (clickable, example data): https://claude.ai/artifact/BF8PpLuh4D1roJLjLkkcN7

### How it's used
- **Laptop** for browsing, adding wines, processing the Inbox and stock counts.
  ~500 wines, so search and filters are the main way around, not scrolling.
- **Phone** mainly for two things: recording a bottle being opened, and
  snapping labels of new bottles to process later. Everything else still works
  on the phone, but isn't optimized for it.
- Users are comfortable with technology; the UI can be dense and doesn't need
  to explain itself at length.

### Look
- Name: **CruControl** (top bar, page titles, login, home-screen app);
  "Cellar" is the main tab.
- Clean, not wine-themed: system font stack (no web fonts), near-white /
  near-black backgrounds, thin dividers rather than boxes, one blue-grey
  accent. Dark mode follows the system setting from day one.
- The only other colors are the small wine-type dots (red, white, rosé,
  sparkling, dessert, fortified) and the drink-window pills (ready, drink
  soon, past window, not yet).
- Tabular numbers in tables; large tap targets on the phone.

### Navigation
- **Top tabs on the laptop:** Cellar · Drink soon · Inbox (count) · Locations ·
  Add wine, with Settings at the right. Below ~700px the same links become a
  **bottom bar** on the phone: Cellar · Capture · Inbox · More.
- Every view has a real URL, including search, filter and sort state
  (`/wines?type=red&unit=3&sort=-vintage`), so browser tabs, bookmarks and Back
  all work.
- Installable as a home-screen web app (manifest + icon, `display: standalone`).
  No offline support.

### Pages
- **Cellar** (`/`, `/wines`) — a dense, sortable table: type dot · producer and
  wine · vintage · region · bottles · location · drink window · value. Search
  box always visible (`/` focuses it; ignores case and accents). Filter chips
  above the table with counts (type, window status, storage unit, plus
  country/region and grape). A totals line follows the current filter
  (wines · bottles · value) and mentions bottles in the Inbox and not found
  yet. Arrow keys move through rows, Enter opens one. Clicking a row opens the
  wine in a side panel; `/wines/<id>` is the same content as a full page.
- **Drink soon** (`/drink-soon`) — the Cellar table with the window filter set
  to drink soon + past window.
- **Wine detail** (`/wines/<id>`) — full info; lots with location, quantity,
  price and an "Opened one" button each; not-found bottles; tasting history;
  Add bottles; Edit.
- **Add / edit wine** (`/wines/new`, `/wines/<id>/edit`) — one form. When
  producer + vintage match an existing wine it offers "add bottles to that
  wine" instead. Remembers the last storage unit and rack used. Barcode scan
  and label photo/OCR prefill this same form.
- **Inbox** (`/inbox`) — captures waiting to be processed. Opening one shows
  the photo and the OCR text on the left and the Add form, prefilled, on the
  right. Suggested matches (same barcode; same producer and vintage; same
  wine, other vintage) appear above the form: an exact match turns it into one
  click, "add N bottles to this wine"; another vintage copies grapes, region
  and country. Also: discard.
- **Locations** (`/locations`) — pick a storage unit; lots listed rack by rack.
  This is where stock counts happen (see below).
- **Settings** (`/settings`) — alert email and digest options, test email,
  download backup, and management of storage units and grapes (`/storage`,
  `/varietals`).
- **Login** — password form.

### Stock count (Locations)
- Walk the racks of a unit. For each lot, **−** means a bottle isn't there: it
  goes to a **Not found yet** panel (it may be on another rack or in another
  unit, or may have been drunk; you can't know until the count is done).
  **+** means one more than recorded.
- **Found one here** on a rack: put a bottle from Not found yet on that rack;
  or search the cellar for one that isn't missing (it's moved off its
  recorded rack, or added as a new bottle if none is recorded); or **New wine,
  not in the cellar**: producer, name, vintage, bottles → an Inbox capture
  already assigned to this rack.
- Tick each rack **Counted**; a progress bar per unit.
- A count covers every unit and is saved on the server as you go, so it can
  span several sessions and devices. **Finish count…** asks what happened to
  each bottle still not found (keep looking / drunk / gone) and applies
  everything at once; **Cancel count** throws the draft away.
- Inbox bottles assigned to the unit are listed separately with a Process link.

### Phone
- **Opened one** (`/` on the phone): opens to search, with Drink soon and
  Recently opened below. Tap a wine → where it is (unit and rack, large) → one
  big **Opened one** button. If the wine is in several places, pick which
  bottle. Then an optional half-star rating and note, Done, and Undo. A
  normal case is three taps.
- **Capture** (`/capture`): opens the camera. Snap the front label (a barcode
  in the shot is read too), set bottles and location (both remembered for the
  next shot), optional note, then **Save, next bottle** or **Save and
  finish**. No typing needed. The photo is resized on the phone before upload;
  OCR runs later, on the laptop.

### Front-end approach
- **Jinja pages + htmx** (one vendored file, no CDN). Page routes call the
  `services/` layer directly. Interactive pieces (a table row, the side panel,
  a lot's count, a rack, the Not found yet panel) are Jinja partials: the same
  template renders inside the full page and as the fragment a page route
  returns after a change, which htmx swaps in place. Display code lives only
  in Jinja, never duplicated in JS.
- Page routes are thin, like the API's: parse → service → render. Rules stay
  in services and models, so pages and API can't disagree. Validation errors
  re-render the form fragment with per-field messages.
- CSRF: htmx sends `X-Requested-With` on every request (`hx-headers` on
  `<body>`), which the existing check (task 2.2) accepts. That check and the
  login requirement (2.1) cover page routes as well as `/api/` (signed-out
  page visits redirect to the login page instead of a 401). No form ever
  posts without htmx.
- **JSON API from JS** only for work that is JavaScript by nature: camera
  capture, client-side photo resize and upload, barcode reading (vendored
  library), OCR, and barcode lookup.
- Small hand-written JS for the rest: table keyboard navigation and the `/`
  shortcut.
- Page behavior is tested with the Flask test client (full pages and
  fragments), like the API.

## Data Entry Flows

- **Manual:** standard form.
- **Quick capture (phone) → Inbox (laptop):** snap the label and set bottles
  and location at the moment of buying or unloading; complete the details
  later on the laptop. See `captures` and the Inbox page.
- **During a stock count:** "New wine, not in the cellar" creates an Inbox
  capture on that rack.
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
  on every state-changing request (JSON body or `X-Requested-With`, which htmx
  sends; tasks 2.2 and 10.1).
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

- Barcode scanning from a laptop webcam: support it or leave scanning to the
  phone.

- SMTP provider for alert emails (iCloud Mail vs. Gmail app password vs. other) — decide during implementation.
- Tailscale household setup: number of users vs. free-plan limit → shared
  account or node sharing.
- Off-site Hyper Backup destination (USB drive vs. which cloud provider/tier).
- Whether to add a RAM upgrade to the DS225+ if other containers/packages
  compete for the stock 2 GB.
- Specific UPC lookup API to use (e.g. UPCitemdb) — needs testing for free-tier limits during implementation.
- Exact seed list of varietals to pre-populate.