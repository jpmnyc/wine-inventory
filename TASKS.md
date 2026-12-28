# Wine Inventory — Task List

Phases 0–8: backend, JSON API and deployment (done). Phase 9: backend
additions the UI needs. Phase 10: the UI. See `DESIGN.md` for the full design.

Each task is small, builds only on earlier tasks, and ends in a working,
tested state. Check boxes as you go. Tasks within a phase can mostly be done in
any order once the phase's first task is complete.

## Conventions (apply to every task)

- **Stack:** Python 3.12, Flask 3, SQLAlchemy 2.0 (typed `Mapped[]` models),
  Alembic (wrapped as `flask db ...`), Pydantic v2 for request/response validation,
  pytest. Lint/format with `ruff`.
- **Layout:**
  ```
  wine/
    __init__.py        # create_app()
    config.py
    db.py              # engine/session, SQLite pragmas
    models/            # one module per table group
    services/          # business logic (no Flask imports) — reused by UI later
    api/               # Flask blueprints, thin: validate → call service → serialize
    schemas/           # Pydantic models
    backup.py, integrity.py, alerts.py   # CLI modules (python -m wine.<x>)
  migrations/
  tests/
  ```
- **API shape:** all routes under `/api/v1`. JSON in/out. State-changing
  requests without a JSON body (uploads, body-less DELETE) send
  `X-Requested-With: XMLHttpRequest` (CSRF check, task 2.2). Errors always
  `{"error": {"code": "...", "message": "...", "details": {...}}}` with a
  proper status (400 validation, 401 auth, 404 missing, 409 conflict).
  Validation errors put per-field messages in `details.fields`
  (`{"name": "must not be blank"}`). List endpoints take `limit` (default 50,
  max 200) and `offset`, and return `{"items": [...], "total": N, "limit", "offset"}`.
- **Layers:** services raise Flask-free `ValidationError` / `NotFoundError` /
  `ConflictError` (`wine/validation.py`, `wine/exceptions.py`), mapped to
  400/404/409 in `wine/errors.py`. Request bodies are Pydantic models with
  unknown fields rejected (`wine/schemas`); helpers in `wine/api/common.py`.
- **Tests:** every task adds tests; `pytest` must pass before checking it off.
  Tests use a temp-dir SQLite DB and the Flask test client.
- **Git:** finish each task with one commit (message starts `Task X.Y: ...`) and
  an annotated tag `task-X.Y` on that commit, after checking the box here.
  `git checkout task-X.Y` returns to any finished step; `git diff task-3.1 task-3.2`
  shows exactly what one task changed.
- **Notes:** update `NOTES.md` in the same commit whenever a change affects
  what it records (decisions, deviations, gotchas, deploy steps, API summary,
  status).
- **Config:** everything from environment variables (`.env` in dev via
  `python-dotenv`); paths default under `DATA_DIR` (`/data` in the container,
  `./data` in dev).

---

## Phase 0 — Foundation

### [x] 0.1 Project skeleton
- Replace the PyCharm sample `main.py`. Add `pyproject.toml` (deps + ruff + pytest
  config), `.gitignore` (`.venv`, `data/`, `.env`, `__pycache__`), `.env.example`.
- `wine.create_app(config_overrides=None)` app factory; `wine/config.py` reading
  env vars (`SECRET_KEY`, `DATA_DIR`, `APP_PASSWORD_HASH`, SMTP settings).
- `GET /api/v1/health` → `{"status": "ok"}`.
- JSON error handlers for 400/404/405/500 in the standard error shape.
- `git init` and first commit.
- **Done when:** `flask --app wine run` serves health; `pytest` passes a health
  test and a 404-shape test; `ruff check` is clean.

### [x] 0.2 Database setup
- `wine/db.py`: SQLAlchemy engine on `DATA_DIR/wine.db`; on every connection set
  `PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`.
- Session-per-request (scoped session torn down on app context teardown).
- Alembic migrations in `migrations/`, run via a small `flask db` command group
  (`upgrade`, `downgrade`, `revision -m`, `current`, `history`) in
  `wine/migrate.py`; `render_as_batch=True` (required for SQLite `ALTER TABLE`);
  sequential revision ids (`0001`, `0002`, …); empty `0001` baseline.
  (Plain Alembic rather than Flask-Migrate, which requires Flask-SQLAlchemy —
  models and services stay usable without Flask.)
- **Done when:** `flask db upgrade` creates an empty DB; a test asserts the three
  pragmas are active.

---

## Phase 1 — Data model

### [x] 1.1 Reference tables: `varietals`, `storage_units`
- Models per `DESIGN.md`; `name` unique (case-insensitive) and non-empty.
- Migration + seed command `flask seed-varietals` (idempotent; ~40 common
  grapes — the exact list is an open question, start with a reasonable one).
- **Done when:** migration applies; running seed twice doesn't duplicate rows.

### [x] 1.2 `wines` + `wine_varietals`
- `wines` model per design; `wine_type` as a constrained enum; `vintage`
  nullable (NV); `volume_ml` default 750.
- `wine_varietals` join with optional `percentage`; FK cascades on wine delete.
- Model-level validation: `drink_from_year <= drink_to_year`, `abv` 0–100,
  vintage between 1800 and next year.
- **Done when:** migration applies; tests create a wine with a two-grape blend.

### [x] 1.3 `bottle_lots` + `tasting_events`
- Models per design. `quantity >= 0` (CHECK constraint). `purchase_price`
  stored as integer cents (avoid float money). `rating` stored as integer
  `rating_half_stars` (0–10); a `rating` hybrid property exposes 0.0–5.0 in
  0.5 steps for reads, writes, and queries. *(Decided in 1.3.)*
- A tasting's lot must belong to the same wine: enforced by a composite FK
  `(bottle_lot_id, wine_id) → bottle_lots(id, wine_id)` plus a pre-flush check.
- Deleting a wine with lots/tastings: restrict (409), not cascade.
- **Done when:** migration applies; constraint tests pass (negative quantity rejected).

---

## Phase 2 — Auth

### [x] 2.1 Password login + session
- `flask set-password` CLI: prompts, prints a hash (werkzeug `scrypt`) to put
  in `APP_PASSWORD_HASH`. (Password lives in config, not the DB, per design.)
- `POST /api/v1/auth/login {password}` → sets session cookie;
  `POST /api/v1/auth/logout`; `GET /api/v1/auth/me` → `{"authenticated": bool}`.
- Cookie: `Secure` (configurable off for local dev), `HttpOnly`, `SameSite=Lax`,
  30-day permanent session.
- Protected by default: an app-level check requires login for every `/api/...`
  route unless its view is marked `@public` (health, login, logout, me). A guard
  test fails if the public set changes, so new endpoints can't be left open by
  accident.
- Sessions carry a fingerprint of the password hash, so changing the password
  logs out every device.
- **Done when:** tests show 401 without login, 200 after, 401 after logout.

### [x] 2.2 Rate limiting + CSRF
- Flask-Limiter on login: 5/minute and 20/hour per client IP, counting
  **failed** attempts only (a correct password never uses up the budget, but is
  refused while the limit is hit). Memory storage, per gunicorn worker.
- Client IP: `PROXY_FIX_X_FOR` (default 0) sets how many proxies'
  `X-Forwarded-For` to trust. Must be `1` behind Tailscale serve (task 8.2),
  otherwise every client looks like `127.0.0.1` and shares one limit.
- CSRF for the JSON API: reject state-changing requests (`POST/PUT/PATCH/DELETE`)
  unless `Content-Type: application/json` or a custom `X-Requested-With`
  header is present (multipart uploads must send the header). Combined with
  `SameSite=Lax`, this blocks cross-site form posts. Body-less `DELETE`s and
  `POST`s (e.g. logout) must send the header too. Skipped for unknown
  routes/methods so 404/405 come through unchanged.
- **Done when:** tests show the 6th rapid login gets 429, and a form-encoded
  POST without the header gets 403.

---

## Phase 3 — Core CRUD API

### [x] 3.1 Varietals & storage units
| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/varietals` | `?q=` name filter; sorted by name |
| POST | `/api/v1/varietals` | 409 on duplicate name |
| GET/PATCH/DELETE | `/api/v1/varietals/<id>` | delete → 409 if used by a wine |
| GET/POST | `/api/v1/storage-units` | |
| GET/PATCH/DELETE | `/api/v1/storage-units/<id>` | delete → 409 if lots reference it |
- Responses include usage counts so the UI can show them and grey out delete:
  varietals `wine_count`; storage units `lot_count`, `bottle_count`.
- Duplicate check in the service uses `str.casefold()` before insert/rename:
  the DB's `NOCASE` unique constraint only folds ASCII, so it would allow
  "Grüner Veltliner" alongside "GRÜNER VELTLINER".
- **Done when:** full CRUD tests incl. duplicate (incl. non-ASCII case) and
  in-use conflicts.

### [x] 3.2 Wines
| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/wines` | body may include `varietals: [{varietal_id, percentage?}]` |
| GET | `/api/v1/wines/<id>` | includes varietals, lots, tastings, computed drink-window status, bottles on hand |
| PATCH | `/api/v1/wines/<id>` | sending `varietals` replaces the whole blend |
| DELETE | `/api/v1/wines/<id>` | 409 if lots/tastings exist |
- Blend validation: percentages optional, but if given must sum ≤ 100; no
  duplicate varietal in one wine; unknown `varietal_id` → 400 naming the item
  (`varietals.1.varietal_id`). `varietals: null` or `[]` on PATCH clears the blend.
- Detail also returns `drink_status` and `bottles_on_hand`; timestamps are ISO
  8601 UTC with `Z`, dates ISO. `label_photo_path` isn't client-editable
  (photos get their own endpoints in 5.1).
- **Done when:** tests cover create/read/update/delete and each validation rule.

### [x] 3.3 Bottle lots
| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/wines/<id>/lots` | quantity ≥ 1, price in cents, storage unit + rack |
| PATCH | `/api/v1/lots/<id>` | move location, correct quantity/price |
| GET | `/api/v1/lots/<id>` | includes `wine_id` |
| DELETE | `/api/v1/lots/<id>` | 409 if tastings reference it (suggests quantity 0 instead) |
- Unknown `storage_unit_id` → 400; `null` unassigns. `wine_id` can't be changed.
- **Done when:** tests cover CRUD and moving a lot between storage units.

### [x] 3.4 Tastings (decrements inventory)
| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/wines/<id>/tastings` | optional `bottle_lot_id`; if given, decrement that lot by 1 in the same transaction |
| PATCH | `/api/v1/tastings/<id>` | rating/notes/date only |
| DELETE | `/api/v1/tastings/<id>` | restores the lot's quantity by 1 if one was decremented |
- Decrementing a lot already at 0 → 409. Lot must belong to the same wine → 400.
- If `bottle_lot_id` is omitted and the wine has exactly one lot with stock,
  use it; if several, require the client to choose (400 listing lot ids); if
  none has stock, log without a lot.
- `consume: false` logs a tasting without taking a bottle (e.g. at a restaurant).
- Decrement runs in SQL (`quantity = quantity - 1`) so two devices can't both
  take the last bottle: the loser hits the `quantity >= 0` CHECK → 409.
- Dates more than a day in the future → 400. `GET /api/v1/tastings/<id>` added.
  Responses include the lot's new quantity; DELETE returns 200 with the
  restored lot instead of 204.
- **Done when:** tests prove quantity changes are atomic (a failing insert
  leaves quantity unchanged) and delete restores stock.

---

## Phase 4 — Queries & derived values

### [x] 4.1 Inventory list / search
- `GET /api/v1/wines` with filters: `q` (producer/name/region text),
  `type`, `country`, `region`, `varietal_id`, `storage_unit_id`,
  `vintage_min`/`vintage_max`, `in_stock` (default true), `drink_status`
  (`not_ready|ready|drink_soon|past`).
- Sort: `producer` (default), `vintage`, `added`, `drink_to`, `value`.
- Each item includes bottles on hand, `value_cents`, grape names, and
  locations (stocked lots grouped by storage unit + rack).
- Details settled in 4.1: `type` and `drink_status` take comma lists;
  `in_stock` is `true` (default) / `false` / `any`; `storage_unit_id` matches
  lots that still hold bottles; a vintage bound excludes NV; sort keys accept
  a `-` prefix for descending, and NV / no-window wines sort last either way.
  Unknown query parameters → 400.
- Text search and country/region matching ignore case **and accents**
  ("chateau" finds "Château") via a `fold()` SQL function registered on every
  connection; the 3.1 name search uses it too.
- **Done when:** tests cover each filter and combinations; query count per
  request is bounded (no N+1 — use `selectinload`).

### [x] 4.2 Drink-window logic (service, no endpoint) — *done in 3.2*
- *Built as part of 3.2, which needed it for the wine detail response:*
  `wine/services/drink_window.py`, tests in `tests/test_drink_window.py`.
  Year-granular; a window with only one end set is handled too.
- One pure function `drink_status(wine, today) -> status` used everywhere.
  Rules: no window → `unknown`; before `drink_from` → `not_ready`; within
  window and `drink_to` within 1 year (configurable) → `drink_soon`; past
  `drink_to` → `past`; else `ready`.
- **Done when:** table-driven unit tests cover every branch and NV wines.

### [x] 4.3 Dashboard
- `GET /api/v1/dashboard` → total bottles, cellar value (Σ qty × price, cents),
  counts by type and storage unit, drink-soon and past-window lists,
  10 most recently added lots, 10 most recent tastings.
- Settled in 4.3: totals also give `unpriced_bottles` (left out of value) and
  `wines_in_stock`; `by_storage_unit` lists every unit (empty ones too) plus an
  unassigned row; drink-soon / past lists cover in-stock wines only, first 10
  by soonest-closing window, with a `total`.
- **Done when:** tests verify the totals against a known fixture.

---

## Phase 5 — Photos & data-entry helpers

### [x] 5.1 Photo upload & serving
- `POST /api/v1/wines/<id>/label-photo` and
  `POST /api/v1/tastings/<id>/photo` (multipart, `X-Requested-With` header).
- Validate with Pillow (JPEG/PNG/HEIC→JPEG if feasible, max 15 MB input),
  strip EXIF, re-encode to JPEG ≤ 1600px long edge (server-side backstop for
  the client-side resize). Save as `uploads/<uuid>.jpg`; store the relative path.
- `GET /api/v1/photos/<filename>` (login required, path-traversal safe).
- Replacing/deleting a photo deletes the old file.
- Settled in 5.1: form field `photo`; accepts JPEG/PNG/HEIC/WebP (pillow-heif);
  EXIF rotation applied before stripping; >50 MP refused (decompression
  bombs); `MAX_CONTENT_LENGTH` 16 MB → 413. `DELETE` on both photo URLs.
  Responses expose `label_photo_url` / `photo_url`, never the file path.
  New file written before the DB commit and removed if it fails; old file
  removed after. Deleting a wine or tasting deletes its photo file. Photos
  served with `immutable` caching; all responses get `nosniff`.
- **Done when:** tests upload a fixture image, fetch it, and reject a
  non-image and a `../` path.

### [x] 5.2 Label OCR
- `POST /api/v1/ocr/label` (multipart image) → `{"text": "...", "vintage_guess": 2018|null}`.
- `pytesseract` with light preprocessing (grayscale, autocontrast); vintage
  regex: 4-digit years 1900–next year, prefer the one nearest a "vintage"
  keyword, else the most plausible.
- Skip OCR tests automatically if the `tesseract` binary isn't installed.
- Settled in 5.2: same `photo` multipart field and validation as 5.1 (shared
  `load_image()`); nothing is stored. Grayscale + autocontrast, resized into
  1000–2500 px, `--psm 11` (sparse text), 30 s timeout. Missing Tesseract or
  timeout → 503 `ocr_unavailable`. Vintage guess: year after a vintage word in
  several languages (millésime, cosecha, vendemmia, jahrgang…) wins; founding
  years ("Since 1985", "Est. 1952") ignored; common OCR digit slips (O→0, l→1)
  corrected; otherwise most frequent, ties → most recent.
- **Done when:** vintage-guess unit tests pass; OCR test passes on a fixture label.

### [x] 5.3 Barcode lookup
- `GET /api/v1/barcode/<upc>` → `{"found": bool, "producer"?, "name"?, "raw": {...}}`.
- Validate UPC/EAN check digit before calling out. Provider behind a small
  interface (start with UPCitemdb's free trial endpoint); 5 s timeout; cache
  results (hits and misses) in a `barcode_cache` table to save the free quota.
- If a wine in the DB already has this barcode, return it first (`existing_wine_id`).
- Settled in 5.3: accepts EAN-8 / UPC-A / EAN-13 / GTIN-14 (spaces and
  hyphens ignored), normalized to a 14-digit GTIN; the cache and the cellar
  match treat UPC-A and its EAN-13 form as the same product. Cellar matches
  return `existing_wines` (every vintage sharing the code) and skip the
  provider. Cache TTL: hits 180 days, misses 30; provider failures (network,
  429, error codes) aren't cached → 503 `barcode_lookup_unavailable`.
  Response: `gtin, existing_wines, found, producer, name, source
  (cellar|cache|upcitemdb), raw`. Stdlib `urllib`, no new dependency.
- **Done when:** tests use a mocked provider; check-digit tests pass.

---

## Phase 6 — Backup & integrity (see DESIGN.md "Backup & Integrity")

### [x] 6.1 Backup command
- `python -m wine.backup`: skip-if-unchanged, online backup API copy,
  `integrity_check` on the copy, SHA-256, append to `manifest.json`
  (write via temp file + atomic rename), hash new/changed photos, prune
  48 hourly / 30 daily / 12 monthly.
- Settled in 6.1: "unchanged" = same **content fingerprint** (hash of schema +
  every row) as the last backup — byte comparison doesn't work because SQLite
  header counters differ between copies. Copies are converted to a single
  self-contained file (no `-wal`). Problems are queued in
  `logs/pending-alerts.jsonl` (not the DB, which may be what's broken) for the
  alerts job to email (7.2). Logs in `logs/backup.log`. Exit code 1 on failure.
- **Done when:** tests cover skip-if-unchanged, retention pruning with fake
  timestamps, and that a corrupted copy is rejected (simulate by patching the check).

### [x] 6.2 Startup verification + auto-restore
- `python -m wine.integrity startup`: `quick_check`; on failure move
  `wine.db{,-wal,-shm}` aside, restore newest backup that matches its
  manifest hash and passes `integrity_check`, log to `logs/integrity.log`,
  queue an alert email. Exit non-zero if nothing restorable.
- Settled in 6.2: a **missing** DB while backups exist is restored too (only no
  DB *and* no backups counts as a fresh install). If nothing is restorable a
  `RESTORE_FAILED` marker is written; every later start refuses ("blocked")
  until a person removes it — otherwise the next start would create an empty
  DB. Exit 0 for ok/fresh/restored, 1 for failed/blocked. Logs in
  `logs/integrity.log`; alerts say which backup was used and from when.
- **Done when:** a test writes garbage bytes into a copy of the DB and the
  command restores the latest good backup; a second test with all backups bad
  exits non-zero.

### [x] 6.3 Weekly verification
- `python -m wine.integrity verify`: re-hash all backups and photos against the
  manifest, `integrity_check` the newest backup, return a report object.
- Settled in 6.3: also `quick_check`s the live DB and confirms every photo the
  DB references exists; backups on disk but not in the manifest are warnings.
  `VerifyReport.to_text()` is what the weekly email will include. Exit 1 on
  problems.
- **Done when:** a test flips a byte in a backup and the report flags it.

### [x] 6.4 Download backup endpoint
- `GET /api/v1/backup/download` → streams a zip of a fresh, integrity-checked
  DB copy + `uploads/` + `manifest.json`.
- Settled in 6.4: a *fresh* copy (not the last hourly backup), so it includes
  the latest changes; built in a temp file (not memory), JPEGs stored
  uncompressed, `Cache-Control: no-store`, `wine-backup-<UTC time>.zip`.
  Integrity failure → 503 `backup_failed`. Zip layout mirrors DATA_DIR
  (`wine.db`, `uploads/…`, `backups/manifest.json`) so it can be unpacked
  straight into a data folder.
- **Done when:** test unzips the response and opens the DB.

---

## Phase 7 — Alerts & settings

### [x] 7.1 Settings
- `settings` key/value table (alert email, drink-soon horizon in years, alert
  enabled flag). SMTP credentials stay in env, not the DB.
- `GET /api/v1/settings`, `PATCH /api/v1/settings`.
- `POST /api/v1/settings/test-email` sends a test message.
- Settled in 7.1: settings are `alert_email`, `drink_soon_years` (0–10,
  default 1), `weekly_digest_enabled`, `digest_when_empty`; GET also reports
  `mail_configured`. The horizon is now live in wine detail, the inventory
  filter and the dashboard. `wine/mail.py` (built here for test-email; 587 =
  STARTTLS, 465 = implicit TLS, 20 s timeout). test-email: 400 without an
  address, 503 `mail_not_configured`, 502 `mail_failed`, 5/minute limit.
- **Done when:** tests cover read/update and validation (email format).

### [x] 7.2 Email sender + weekly digest
- `wine/mail.py`: `smtplib` + STARTTLS on 587; one function used by alerts and
  integrity notifications. Tests use a fake SMTP server (`aiosmtpd` or a mock).
- `python -m wine.alerts weekly`: drink-soon / past-window digest, plus the
  result of `integrity verify` and any pending integrity alerts. No email if
  nothing to report (configurable).
- Settled in 7.2: also `python -m wine.alerts send-pending` to email queued
  alerts right away (run after the startup check and each hourly backup).
  Disabling the digest never silences integrity problems or queued alerts.
  Queued alerts are cleared only after a successful send. `ALERT_EMAIL` env is
  the fallback recipient when no address is set or the DB can't be opened.
  Exit 0 for sent / nothing to send, 1 otherwise; logs in `logs/alerts.log`.
- **Done when:** tests assert the digest content for a fixture cellar.

---

## Phase 8 — Packaging & deployment

### [x] 8.1 Container image
- `Dockerfile`: `python:3.12-slim`, `apt install tesseract-ocr`, non-root
  user, `/data` volume. Entrypoint: `python -m wine.integrity startup` →
  `flask db upgrade` → `gunicorn -w 2 'wine:create_app()'`. (Integrity first,
  decided in 6.2: never migrate a damaged file, and a restored backup may need
  upgrading.) Run `python -m wine.alerts send-pending` right after the
  startup check (non-fatal) so a restore is reported immediately. If startup exits non-zero, serve a static 503 maintenance page
  instead of crash-looping.
- `HEALTHCHECK` on `/api/v1/health`.
- Settled in 8.1: code runs from `/app` (not pip-installed — migrations sit
  beside the package); deps from pinned `requirements.txt`; tini as PID 1;
  `HOME=/tmp` for arbitrary uids; Tesseract + 5 extra languages via
  `OCR_LANGS`; grapes seeded only on a fresh install; failed startup check →
  stdlib 503 maintenance page (healthcheck unhealthy). Config strips one pair
  of quotes from env values (`docker run --env-file` keeps them). Verified:
  fresh start, login, data survives restart, auto-restore after corruption,
  maintenance page + blocked restart, multi-language OCR, and a linux/amd64
  build (emulated).
- **Done when:** `docker build` + `docker run -v ./data:/data` serves health
  locally and survives a restart with data intact.

### [x] 8.2 Compose project with Tailscale sidecar
- `compose.yaml`: `tailscale` service (`TS_AUTHKEY`, `TS_HOSTNAME=wine`,
  `TS_USERSPACE=true`, `TS_SERVE_CONFIG` → HTTPS 443 → app :8000, state bind
  mount) and `app` with `network_mode: service:tailscale`. `env_file` points
  to the config folder. Set `PROXY_FIX_X_FOR=1` (Tailscale serve is one proxy hop).
- Settled in 8.2: files in `deploy/` (`compose.yaml`, `tailscale-serve.json`,
  `.env.example` for compose variables: `WINE_ROOT`, `PUID`/`PGID`,
  `TS_AUTHKEY`, `TS_HOSTNAME`). App binds `127.0.0.1:8000` inside the shared
  namespace — reachable only via Tailscale serve. `TS_AUTH_ONCE=true`. An auth
  key is effectively required (interactive login link times out after 60 s).
  Tailnet prerequisites: MagicDNS + HTTPS Certificates enabled. Verified from
  the Mac: valid Let's Encrypt cert for `wine.<tailnet>.ts.net`, login with a
  `Secure` cookie, app sees the real client tailnet IP, not reachable from the
  host/LAN.
- **Done when:** on a dev machine, `https://wine.<tailnet>.ts.net/api/v1/health`
  responds from another tailnet device.

### [x] 8.3 Deploy to the DS225+
- Full runbook: **`DEPLOY.md`** (written after 8.2). The NAS itself doesn't
  join the tailnet — only the `wine` sidecar, which exposes just HTTPS 443 — so
  DSM isn't reachable via Tailscale and no ACL work is needed for that.
- Checklist (details in `DEPLOY.md`):
  - [x] Create `WineInventory` shared folder **with data checksum enabled**;
    subfolders `data/`, `config/`, `tailscale/`.
  - [x] Install Container Manager; import the project; set `.env`.
  - [x] Task Scheduler (root): hourly `docker exec <app> sh -c 'python -m
    wine.backup; python -m wine.alerts send-pending'`; weekly
    `docker exec <app> python -m wine.alerts weekly`.
  - [x] Set `ALERT_EMAIL` in `.env` as the fallback recipient.
  - [x] Snapshot Replication daily on the share; monthly Data Scrubbing.
  - [ ] Hyper Backup to the off-site destination. *(Skipped for now, by
    choice — see `NOTES.md` §9.)*
  - [ ] Household access: Tailscale on each device (same account, invited
    users, or the `wine` machine shared) — see `DEPLOY.md` §11.
  - [x] Optional: registrar forward `wine.<domain>` → ts.net URL.
    *(`wine.patrickmahoney.com`, via a Cloudflare Redirect Rule — see
    `DEPLOY.md` §11.)*
  - [x] Restore drill: stop the app, corrupt `wine.db`, start, confirm
    auto-restore and alert email.
- **Done when:** the restore drill passes on the NAS.

---

## Phase 9 — Backend additions for the UI (see DESIGN.md "Data Model")

### [x] 9.1 Tastings without a date
- Migration `0007`: `tasting_events.date` becomes nullable. The API still
  defaults an omitted date to today; an explicit `"date": null` means unknown
  (POST and PATCH).
- Undated tastings sort after dated ones in wine detail, the dashboard's
  recent tastings and the digest.
- Settled in 9.1: the digest doesn't list tastings, so only wine detail and
  the dashboard needed the ordering. "Today" is now set in
  `TastingEvent.__init__` rather than as a column default (a column default
  would also replace an explicit `None`). The service takes
  `date_=TODAY` (default) / a date / `None`. Downgrade gives undated tastings
  today's date.
- **Done when:** tests cover creating, editing and listing undated tastings.

### [x] 9.2 Captures (the Inbox)
- Migration `0008`: `captures` table per design.
- `POST /api/v1/captures` (multipart: photo, quantity, storage unit, rack,
  note, barcode — all but quantity optional; a capture with no photo needs a
  producer). Photo handled like label photos (5.1).
- `GET /api/v1/captures` (newest first), `GET/PATCH/DELETE /api/v1/captures/<id>`.
  GET-by-id runs OCR on first open and caches `ocr_text` + the vintage guess.
- Matches on GET-by-id: same barcode; same producer and vintage (folded);
  same producer and wine name, other vintage.
- `POST /api/v1/captures/<id>/process`: either `wine_id` (add a lot) or a
  full wine body (create), plus the lot fields; one transaction; the photo
  becomes the wine's label photo when it has none; the capture is deleted.
- Dashboard and the inventory list report `inbox_bottles`; storage-unit
  usage counts include captures assigned to the unit.
- **Done when:** tests cover create (with and without a photo), lazy OCR,
  each match type, processing both ways (and rollback on failure: no wine,
  lot or orphaned file left behind), and delete removing the photo.
- Settled in 9.2: `quantity` defaults to 1 (the phone's usual case). POST
  takes multipart (photo + form fields; empty fields ignored) or JSON (no
  photo). Barcodes are stored as 14-digit GTINs. Capture → storage unit is
  `ON DELETE SET NULL` (a location hint never blocks deleting a unit); usage
  counts gain `inbox_bottle_count`. GET-by-id returns `ocr.status`
  (`done` / `no_photo` / `unavailable` — failures aren't cached) and up to 5
  `matches`, each `same_wine` (vintage agrees; NV with NV) or `other_vintage`,
  `matched_on` `barcode` or `name`; label-text matching needs the producer
  (and the wine's name, if it has one) as whole words. Processing copies the
  capture's barcode to a wine that has none, keeps the photo as the label
  photo when the wine has none (else deletes it), returns `{wine, lot}`. The
  list response also has `bottles`; `GET /wines` has `inbox_bottles`. Wine
  and lot creation split into `build_wine` / `build_lot` (no commit) so
  processing is one transaction. The integrity check counts capture photos
  as referenced.

### [x] 9.3 Stock counts and not-found bottles
- Migration `0009`: `counts`, `count_changes`, `count_racks`;
  `bottle_lots.unaccounted_qty` (CHECK ≥ 0) and `unaccounted_since`.
- At most one open count (partial unique index on `finished_at IS NULL`).
- `GET /api/v1/counts/current` (open count with changes, ticked racks, and
  per-lot "expected now" numbers, or `null`); `POST /api/v1/counts`
  (start; 409 if one is open); `DELETE /api/v1/counts/current` (cancel).
- `POST /api/v1/counts/current/changes`, `DELETE …/changes/<id>`;
  `PUT/DELETE /api/v1/counts/current/racks/<unit_id>/<rack>`.
- `POST /api/v1/counts/current/finish` with a resolution (`keep` | `drunk` |
  `gone`) for each lot with bottles still not found; one transaction. `drunk`
  logs undated tastings linked to the lot without decrementing again; `keep`
  sets `unaccounted_qty` / `unaccounted_since`; placed bottles join an existing
  lot of that wine on the target rack or split into a new lot (same price and
  purchase info).
- Bottles already not found from an earlier count can be placed or resolved
  in a later one.
- Lot, wine-detail, inventory and dashboard responses include not-found
  bottles (kept out of `quantity` and value).
- **Done when:** tests cover each change kind, cancel, finish with every
  resolution, a lot split, a tasting logged mid-count (deltas still add up),
  and the one-open-count rule.
- Settled in 9.3: one open count via a UNIQUE, nullable `counts.is_open`
  (TRUE while open, NULL once finished) — a partial unique index on
  `finished_at IS NULL` doesn't work because NULLs never clash. Racks are
  ticked with `PUT /counts/current/racks` `{storage_unit_id, rack_number,
  counted}` (rack names are free text, so not in the path). Resolutions are
  a list `[{lot_id, resolution}]`; lots left out keep looking. Actions with
  no open count → 409; `GET /counts/current` → `{"count": null}`. Each
  change call returns the whole count. Guards: can't mark more missing than
  on the shelf, place more than not found, or undo a change later ones rely
  on (409). A bottle marked missing and then logged as opened isn't taken
  off twice (clamped at finish). "Drunk" tastings carry the note "Not found
  during a stock count." A lot or storage unit used by an open count can't
  be deleted (409). No DB CHECK on `unaccounted_qty` (see `NOTES.md` §7);
  the model validator enforces ≥ 0. Responses gain `unaccounted_qty` /
  `unaccounted_since` on lots, `bottles_not_found` on wines and inventory
  items, `not_found_bottles` in dashboard totals.

---

## Phase 10 — UI (see DESIGN.md "User Interface")

### [x] 10.1 Page shell
- Base Jinja layout: top tabs on the laptop, bottom bar on the phone, from
  one stylesheet; CSS color tokens for light and dark; system fonts.
- Login and logout pages. Extend the login requirement (2.1) and the CSRF
  check (2.2), which today cover `/api/` only, to page routes: signed-out page
  requests redirect to login; state-changing page requests need
  `X-Requested-With`. Static files stay public.
- Vendored htmx with `X-Requested-With` sent on every request; a pattern for
  page routes returning a full page or a fragment from the same partial, and
  for re-rendering a form fragment with field errors.
- Small JS module for the JSON API calls the camera/upload flows need.
- Web manifest + icons (home-screen install).
- **Done when:** signed-in navigation works between placeholder pages on a
  laptop and a phone; tests cover the login redirect, CSRF on a page route
  (refused without the header), a fragment response,
  and a form fragment re-rendered with errors.
- Settled in 10.1: `wine/pages/` (blueprint + `common.py`: `render(page,
  partial)` gives htmx the partial and everyone else the page;
  `render_form_errors` re-renders a partial with `errors`, 422). Pages are
  protected by default like the API (`@public` opts out; static files are
  public). Signed out: a page visit → 302 to `/login?next=…`; an htmx call →
  401 + `HX-Redirect` back to the page it came from. `next` is limited to
  paths on this site. Errors on pages are HTML: a full error page, or for
  htmx the message swapped into `#flash` (`HX-Retarget`). htmx swaps every
  response except 204 (`htmx-config` in `base.html`). The page and API logins
  share one rate-limit budget. Placeholders stand in for the pages of
  10.2 – 10.9; `/more` is the phone's More tab. htmx 2.0.4 vendored (same
  SHA-256 from unpkg and jsDelivr). Icon: a 3×3 grid of circles (a rack, end
  on) on the accent color.

### [x] 10.2 Cellar table and Drink soon
- `/wines` (and `/`): table, search, filter chips with counts, sortable
  headers, totals line; all state in the query string. Keyboard: `/`, ↑ ↓,
  Enter. `/drink-soon` presets the window filter.
- **Done when:** filters, sort and search round-trip through the URL; tests
  render the page against a fixture cellar.
- Settled in 10.2: chips for type, drink window and storage unit; country,
  region (once a country is picked) and grape are selects with counts, since
  they can be long lists. Counts leave out their own group's filter, so the
  choices within a group don't hide each other. Search matches every word
  separately across producer, name, region, country, grape and vintage
  ("ridge 2019"); the JSON API's `q` got the same change. New sort keys
  `region` and `bottles` (API too). URL parameters: `q`, `type`, `window`
  (`any` = none, for Drink soon's preset), `unit`, `country`, `region`,
  `grape`, `stock=any`, `sort`; empty ones are dropped. All matches are
  shown, no paging (~500 wines). Money shows as whole dollars. Rows open
  `/wines/<id>` (placeholder until 10.3; the side panel comes with it). On
  the phone the region, location, value and window columns are hidden and
  the window pill sits under the name. Services: `inventory.totals()` and
  `inventory.facet_counts()`.

### [x] 10.3 Wine detail
- `/wines/<id>` page and the same content as a side panel from the table.
- Opened one per lot (with Undo), tasting history, edit/delete a tasting,
  not-found bottles shown.
- **Done when:** opening a bottle from the page updates counts without a full
  reload.
- Settled in 10.3: `_wine.html` is both the page and the side panel (wide
  screens, ≥ 1000px; phones open the page). Opened one logs a tasting dated
  today from that lot; the notice offers Undo (deletes that tasting, so the
  bottle goes back) and "Add rating and note" (opens the edit form). Tastings
  are edited in place (date blank = unknown, half-star select, note) and
  deleted with a confirm; deleting returns the bottle. Every change fires
  `cellar-changed`, which reloads the Cellar results behind the panel.
  Requests from inside the panel carry `X-Panel` so re-renders keep the
  panel's header. Lots with no bottles are hidden unless some are not found.
  "Edit wine" links to `/wines/<id>/edit` (placeholder until 10.4); Add
  bottles comes with 10.4.

### [x] 10.4 Add and edit wine
- One form for `/wines/new` and `/wines/<id>/edit`; blends; first lot on add;
  Add bottles (new lot) from detail. Duplicate check offers adding to the
  existing wine. Remembers the last unit and rack.
- Label photo upload with client-side resize; OCR panel; barcode lookup.
- **Done when:** a wine can be added by hand, from a label photo, and from a
  barcode, and edited.
- Settled in 10.4: grapes are typed by name (suggested from the list); an
  unknown name becomes a new grape in the same save, matched ignoring case.
  Producer, country, region and source suggest values already used. Every
  field problem is reported at once (422, input kept). Same producer + vintage
  (ignoring case and accents; NV with NV) shows a live hint while typing and,
  on save, a 409 notice with "Add the bottles to this wine" or "It's a
  different wine — add it". The last unit and rack live in the session. The
  photo is resized in the browser (1600px JPEG), read by OCR straight away
  (text beside the form, "Use it" for the vintage guess) and saved with the
  form; an unreadable photo still saves the wine, with a warning. Barcode
  lookup fills only empty fields and lists wines already carrying the code.
  Camera barcode scanning is left to 10.8 (Capture). Add bottles opens inline
  on the wine's page or panel and re-renders the wine.

### [x] 10.5 Inbox
- `/inbox`: capture list, photo + OCR text beside the prefilled form, matches,
  add-to-existing, create, discard.
- **Done when:** each capture shape from 9.2's tests can be processed from
  the page.
- Settled in 10.5: the capture page reuses the Add wine form, prefilled with
  what was typed or read (vintage: typed, else the label's guess), the
  barcode as printed, the capture's bottles, location and rack, and the
  capture date as the purchase date; its note sits above the bottle fields.
  When nothing was typed, the best match's producer starts the form; its
  country comes along whenever the producer is that wine's (typed or not). A same-wine match is one click ("Add these bottles to this wine",
  with the form's bottle fields); a barcode alone doesn't say which vintage,
  so it's offered like another vintage: "Use its details" refills the form
  with that wine's producer, name, type, country, region, size and grapes,
  keeping this capture's vintage. Saving or discarding goes on to the next
  capture (newest first). Capture dates show in local time: the container
  now sets `TZ` (default America/New_York) and ships `tzdata`.

### [x] 10.6 Locations and stock count
- `/locations`: units with counts, racks, −/+ per lot, Not found yet panel,
  Found one here (from not-found, from cellar search, or new wine → Inbox),
  Counted ticks and progress, Finish count with resolutions, Cancel count.
- **Done when:** a count started on one device can be continued on another
  and finished.
- Settled in 10.6: the first change starts the count (no Start button); it
  lives on the server, so any device picks it up on load. − takes back an
  extra first, else marks one missing; + brings a missing one back first,
  else counts one extra. Found one here offers Not found yet (back on its own
  rack that just undoes the missing), a cellar search (a bottle of a wine with
  bottles on another shelf is a move: missing there, placed here; with none on
  a shelf it's an extra bottle not on record), or a new wine, which becomes an
  Inbox capture on that rack with the note "Found during a stock count".
  Racks list only lots with bottles (or changes in this count), in natural
  order, unracked last. Finish count is its own page with Keep looking /
  Drunk / Gone per lot still not found; Cancel count asks first.

### [x] 10.7 Phone: Opened one
- Phone home: search, Drink soon, Recently opened; wine view with locations;
  Opened one; lot choice when needed; optional half-star rating and note;
  Undo.
- **Done when:** the three-tap path works on an iPhone over Tailscale.
- Settled in 10.7: a phone is told apart by its user agent ("Mobi"); `/` on
  a phone is the phone home (search; Drink soon and Recently opened when the
  box is empty), and the full Cellar table stays at `/wines` (linked from the
  home). Laptops and iPads are unchanged. The flow is its own pages:
  `/opened/<wine>` (where it is, large; one Opened one button, or "which
  bottle?" when it's in several places), then `/opened/tastings/<id>`
  (half-star rating as ten radios, CSS only; note; Done, or Undo, which
  deletes the tasting and puts the bottle back). Recently opened = the last
  five wines a bottle was taken from. Search lists wines with bottles left.
  Checked in headless Chrome as an iPhone, then on a real iPhone over
  Tailscale after the 2026-11-19 deploy.

### [x] 10.8 Phone: Capture
- `/capture`: camera input, client-side resize, barcode read from the photo
  (vendored library), bottles and location remembered between shots, Save
  and next / Save and finish.
- **Done when:** a mixed case can be captured on the phone and appears in the
  laptop Inbox.
- Settled in 10.8: a page route (`POST /capture`, multipart through htmx)
  rather than the JSON API, like the Add form: `capture.js` resizes the photo
  into the file input and puts the barcode in a hidden field, and the form
  carries both. Barcode reader: zxing-wasm 3.1.6, vendored, loaded on the
  first photo. Location is the same remembered one as the Add form's; the
  bottle count carries over between shots and goes back to one on Save and
  finish, which opens the Inbox. The note isn't carried over. Errors (no
  photo, bad count) show above the form and leave it, photo included, as it
  was. Checked in headless Chrome as an iPhone (a 4000×3000 photo with a
  small EAN-13 read after resizing; three bottles in a row; Save and finish
  to the Inbox); the real-iPhone camera check comes with the next deploy.
- Later: reading the barcode is opt-in ("Read the barcode from the photo",
  off by default, not remembered). The ~1 MB reader download and the decode
  held up Save on a bad connection, and the barcode is rarely needed.
- Later: Save, next bottle puts the bottles back to one too (only the
  location and rack carry over).

### [x] 10.9 Settings and reference data
- `/settings`: alert email and digest options, test email, download backup;
  `/storage` and `/varietals` management (usage counts, delete disabled when
  in use).
- **Done when:** everything the Settings API exposes can be changed from the
  page.
- Settled in 10.9: one form for the four settings (Save re-renders it, with
  "Saved." or field errors); unticked boxes are off. The test-email button
  shares `send_test_email()` with the API (same rate limit), is disabled when
  SMTP isn't configured (the form says so), and answers in `#flash`. Backup:
  a plain link to `GET /api/v1/backup/download`, plus when the newest kept
  hourly copy was made (from the backup manifest). `/storage` and
  `/varietals` are one page built twice (`wine/pages/reference.py`, like the
  API's blueprint factory): add, rename in place (`?edit=<id>`), delete with a
  confirm; every action re-renders the list with its message out of band.
  Delete is disabled while lots (even empty ones) or wines use an entry;
  Inbox bottles don't block it, and the confirm says they'll lose their
  location. The page calls varietals "grapes", in its messages too. The
  placeholders module is gone; `/more` has its own. Checked in headless
  Chrome at laptop and iPhone widths.

---

## Phase 11 — Cleaning up real data

### [x] 11.1 Possible duplicates
- `/duplicates` (from Settings): wines entered twice under different
  spellings, with Merge (bottles keep their locations; tastings move too) and
  "Different wines"; producers typed more than one way, with "Use this
  spelling". A backup is made before every merge.
- **Done when:** a wine typed two ways can be merged into one without losing
  a bottle, a location or a tasting, and the page stops suggesting pairs
  marked as different.
- Settled in 11.1: names are compared after `normalize` (folded, punctuation
  gone, Ch./Dom./St./Mt. spelled out, filler words such as Vineyards, Winery,
  Estate, Wine dropped), then alike if equal ignoring spaces, one's words
  contain the other's, or a typo apart (`SequenceMatcher` ≥ 0.85). Wines are
  suggested only within one vintage (NV with NV), so different vintages of one
  wine never are; a wine with no name joins a group only when there's exactly
  one it could be. Groups are a union-find over alike pairs. Merge: the kept
  wine (suggested: most bottles + tastings, then oldest) keeps its details,
  blank ones are filled from the others, notes are added together, and the
  label photo and grapes come over if it has none; the composite tasting→lot
  key means tastings are unhooked from their lots, both moved, then hooked
  back up, in one transaction. "Different wines" stores every pair
  (`not_duplicates`, migration `0011`, cascade-deleted with the wine).
  Producer spellings group exact `normalize` matches only (typos show up as
  wine duplicates instead); the default is the most used, then the fullest.
  Checked in headless Chrome at laptop and 390px widths.

### [x] 11.2 Drop-down fields
- Producer, wine name, country, region, grapes and source (From) offer a
  pick-list of values already used and still accept new ones. The wine name
  lists the names already used with the producer entered.
- **Done when:** on an iPhone or iPad the list shows under the field when it's
  tapped, narrows as you type, and a new value can still be typed.
- Settled in 11.2: one drop-down in `app.js` for any `<input data-combo="dl-…">`
  (delegated listeners, so forms swapped in by htmx work as they arrive). Its
  values come from the server-rendered `<datalist>`, which page code may swap
  (regions by country, and now wine names by producer: `names_by_producer`
  in `form_suggestions`, keyed by folded producer). The browser's own datalist
  UI isn't used: Safari on iPhone and iPad only shows it as chips above the
  keyboard. Matching ignores case and accents; values starting with what's
  typed come first, then ones containing it (60 shown at most); a last row
  "Add “…”" when the text is new. Tap or ↑/↓ + Enter picks (Enter doesn't
  submit the form while a row is highlighted), Escape or Tab closes; a pick
  fires input + change so the region list, the name list and the "you already
  have this" hint follow. The list sits inside the field's container, so it
  scrolls with the form. Checked in headless Chrome at iPhone width over the
  DevTools protocol: filter, tap and keyboard picks, names following the
  producer, regions following the country, a new grape row, a new source.

### [x] 11.3 Flag for follow-up
- A wine can be flagged to come back to and review its details: **Flag for
  follow-up** on the wine page, the side panel and the phone view; **Clear**
  when done. The Cellar has a "Flagged" chip listing only flagged wines, and
  their rows show ⚑.
- **Done when:** a wine flagged on the phone shows up under the Cellar's
  Flagged chip on the laptop, and clearing the flag takes it off.
- Settled in 11.3: one nullable `wines.follow_up_at` (migration `0012`, a
  plain ADD COLUMN, so no wine is touched); no reason text, the wine's notes
  are for that. The flag counts and filters with the other chips and hides at
  0; flagged wines with no bottles left need "Show wines with no bottles
  left" like any other.
