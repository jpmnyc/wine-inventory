# Wine Inventory — Development Notes

A record of how the backend was built: the decisions made along the way, why,
what changed from the original plan, and what bit us. Written 2026-10-22 at the
end of task 7.2.

- `DESIGN.md` — what the app is and how it's hosted (the "what").
- `TASKS.md` — the incremental task list, with a "Settled in X.Y" note on each
  finished task (the "plan", kept current).
- `DEPLOY.md` — the step-by-step runbook for the NAS (setup, scheduled jobs,
  restore drill, updates, manual recovery).
- **This file** — the "why", the gotchas, and the hand-off for what's next.

---

## 1. Status

| | |
|---|---|
| Done | Tasks **0.1 – 8.3**, **9.1 – 9.3**, **10.1 – 10.9**, **11.1 – 11.3** (backend, JSON API, Docker image, Compose + Tailscale, deployed on the DS225+ at `https://wine.<tailnet>.ts.net`, last on 2026-11-20 through 10.9 plus the lot-edit and date-input fixes, checked on an iPad and iPhone; 11.1 deployed 2026-11-22; everything through 11.3 and the later fixes (countries list, migrations `0013` – `0014`, grape-cluster icon) deployed 2026-12-30; restore drill passed 2026-10-26). 4.2 was folded into 3.2. |
| Household | Done 2026-11-22: the `wine` machine shared with a second Tailscale account; his Mac, iPad and iPhone all work (`DEPLOY.md` §11). |
| Remaining | Try the drop-downs and the follow-up flag on the iPad and iPhone. Device checks still open: Capture's barcode read on an iPhone (photo, bottles, location and Save, next bottle work; parked by the user 2026-11-22), Settings on phone and laptop. Off-site Hyper Backup (skipped for now, §9). |
| Tests | 913 passing (`pytest`), warnings treated as errors; `ruff check` + `ruff format --check` clean. |
| Repo | Private GitHub repo `jpmnyc/wine-inventory`, branch `main`. |
| Tags | One annotated tag per task: `task-0.1` … `task-8.3` (no `task-4.2`; see 3.2). |
| Migrations | `0001` baseline → `0002` varietals/storage units → `0003` wines/blends → `0004` lots/tastings → `0005` barcode cache → `0006` settings → `0007` tasting date nullable → `0008` captures → `0009` stock counts → `0010` wine country required → `0011` not duplicates → `0012` wine follow-up flag → `0013` countries → `0014` fewer countries. |

### Working agreements
- Each task ends with: box checked in `TASKS.md` → one commit (`Task X.Y: …`)
  → annotated tag `task-X.Y` → push commit and tag.
- `git checkout task-X.Y` returns to any finished step;
  `git diff task-3.1 task-3.2` shows exactly what one task changed.
- `pytest` must pass (warnings are errors) and ruff must be clean before a
  task is checked off.
- **Keep this file current**: any change that adds or alters a decision, a
  deviation from the plan, a gotcha, an operational step, or the API summary
  updates `NOTES.md` in the same commit (and the Status table when a task
  finishes).

---

## 2. How hosting ended up on the Synology

1. Original design: Flask + SQLite on an always-on MacBook, iCloud snapshot.
2. Asked how to host cheaply in the cloud → options were a GCP free-tier
   e2-micro VM, or Cloud Run + Litestream. **Cloud SQL rejected**: billed even
   when idle, the dominant cost for a one-user app.
3. A Synology NAS was offered for snapshots → designed a *pull* model (NAS
   fetches from the app; no NAS credentials in the cloud).
4. The MacBook died → decided to **run the app on the Synology DS225+ itself**
   (Container Manager), reachable only over **Tailscale**. Cost: $0.
5. The iCloud/static snapshot was dropped: everyone uses the live app over
   Tailscale, so effort went into backups instead.
6. UPS judged overkill → power-loss safety is handled in software (WAL +
   `synchronous=NORMAL`, hourly verified backups, startup check with
   automatic restore). Losing a few minutes of edits is acceptable;
   corruption is not.
7. Owned domains: optional; a registrar redirect to the `*.ts.net` URL is
   the suggested use. Done: `wine.patrickmahoney.com` → 302 via a Cloudflare
   Redirect Rule (DNS is on Cloudflare, not Squarespace; `DEPLOY.md` §11).

---

## 3. Developer quickstart

```sh
/usr/local/bin/python3.12 -m venv .venv          # 3.12 to match the container
.venv/bin/pip install -e '.[dev]'
cp .env.example .env                             # then fill in:
#   SECRET_KEY=...            python -c "import secrets; print(secrets.token_hex(32))"
#   SESSION_COOKIE_SECURE=false   (plain-http local dev only)
.venv/bin/flask --app wine set-password          # paste the printed APP_PASSWORD_HASH='...' line
.venv/bin/flask --app wine db upgrade
.venv/bin/flask --app wine seed-varietals
.venv/bin/flask --app wine run --debug
.venv/bin/pytest -q
```

Other commands: `flask db revision -m "..."` (autogenerate; sequential ids),
`flask db downgrade`, `flask db current`, `python -m wine.backup`,
`python -m wine.integrity startup|verify`, `python -m wine.alerts weekly|send-pending`.
`brew install tesseract` for the OCR tests (they skip without it).

Docker (OrbStack on this Mac: `brew install --cask orbstack`):

```sh
docker build -t wine-inventory:dev .                      # native arm64, fast
docker build --platform linux/amd64 -t wine-inventory .   # what the NAS runs (emulated)
docker run -d -p 18000:8000 --env-file app.env --user "$(id -u):$(id -g)" \
    -v "$PWD/data-docker:/data" wine-inventory:dev
```

### Dependencies
`pyproject.toml` holds the ranges; **`requirements.txt` pins exact versions for
the image** and is generated, not hand-edited. After changing dependencies:

```sh
python3.12 -m venv /tmp/lock && /tmp/lock/bin/pip install .
( head -2 requirements.txt; /tmp/lock/bin/pip freeze --exclude-editable | grep -vi '^wine-inventory' ) > requirements.new
mv requirements.new requirements.txt && rm -rf /tmp/lock build *.egg-info
```

---

## 4. Architecture

```
wine/
  __init__.py      create_app(): config → errors → db → security → auth → blueprints
  config.py        everything from env (.env in dev)
  db.py            engine (SQLite pragmas, fold() function), Base, per-request session
  migrate.py       `flask db ...` → Alembic (no Flask-Migrate)
  auth.py          shared password, protected-by-default (API and pages), @public
  security.py      login rate limit, CSRF check, ProxyFix, nosniff
  errors.py        exceptions → JSON {"error": {code, message, details}} under /api/,
                   HTML (error page, or #flash for htmx) elsewhere
  exceptions.py    NotFoundError, ConflictError   (Flask-free)
  validation.py    ValidationError(field, message) + cleaners   (Flask-free)
  models/          SQLAlchemy 2 typed models; field rules via @validates,
                   cross-field rules in validate() (run before every flush),
                   mirrored as DB CHECK constraints where possible
  schemas/         Pydantic request/response models
  services/        business logic, Flask-free (take a Session)
  api/             thin blueprints: parse → call service → dump
  pages/           server-rendered pages (Jinja + htmx): parse → service → render;
                   common.py: full page vs. fragment, form errors (10.1);
                   one module per area (account, cellar, wine, wine_form, …),
                   display.py filters; flashed messages show in base.html's #flash
  templates/       base.html (top tabs / phone bottom bar), pages, `_*.html` partials
  static/          app.css (light/dark tokens), app.js (`api()` for camera/upload
                   flows), capture.js (10.8), manifest.json + icons,
                   vendor/htmx, vendor/zxing-wasm-3.1.6 (barcode reader)
  backup.py, integrity.py, alerts.py, maintenance.py, mail.py
                   maintenance commands, runnable without Flask
  maintenance_page.py  stdlib-only 503 server used when the startup check fails
Dockerfile, docker/entrypoint.sh, requirements.txt   the image (8.1)
deploy/            compose.yaml + Tailscale serve config (8.2), deploy.sh
```

Layering rule: **services never import Flask**, so the later Jinja pages, the
API, and the maintenance commands all share one implementation.

### API summary (all under `/api/v1`, login required unless noted)

| Area | Endpoints |
|---|---|
| Health | `GET /health` *(public)* |
| Auth | `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` *(public)* |
| Varietals | `GET/POST /varietals`, `GET/PATCH/DELETE /varietals/<id>` |
| Storage units | `GET/POST /storage-units`, `GET/PATCH/DELETE /storage-units/<id>` |
| Wines | `GET /wines` (search/filter/sort), `POST /wines`, `GET/PATCH/DELETE /wines/<id>` |
| Lots | `POST /wines/<id>/lots`, `GET/PATCH/DELETE /lots/<id>` |
| Tastings | `POST /wines/<id>/tastings`, `GET/PATCH/DELETE /tastings/<id>` |
| Dashboard | `GET /dashboard` |
| Photos | `POST/DELETE /wines/<id>/label-photo`, `POST/DELETE /tastings/<id>/photo`, `GET /photos/<name>.jpg` |
| OCR | `POST /ocr/label` |
| Barcode | `GET /barcode/<code>` |
| Backup | `GET /backup/download` |
| Settings | `GET/PATCH /settings`, `POST /settings/test-email` |
| Inbox | `GET/POST /captures`, `GET/PATCH/DELETE /captures/<id>`, `POST /captures/<id>/process` |
| Stock counts | `GET/DELETE /counts/current`, `POST /counts`, `POST /counts/current/changes`, `DELETE /counts/current/changes/<id>`, `PUT /counts/current/racks`, `POST /counts/current/finish` |

Conventions: JSON in/out; errors `{"error": {"code", "message", "details"}}`,
validation details as `details.fields = {field: message}`; lists return
`{"items", "total", "limit", "offset"}` (limit default 50, max 200); dates ISO,
timestamps ISO UTC with `Z`; state-changing requests without a JSON body send
`X-Requested-With: XMLHttpRequest`; unknown body fields and query parameters → 400.

---

## 5. Key decisions (and why)

### Data
- **Money in integer cents** (`purchase_price_cents`); `19.99` is rejected so
  dollars can't sneak in.
- **Rating stored as half-stars** (`rating_half_stars` 0–10) behind a `rating`
  hybrid property (0.0–5.0 in 0.5 steps, also queryable) — exact, no float
  drift.
- **Wine type stored as text + CHECK**; rosé is `"rose"` on the wire.
- **Barcode not unique** — producers reuse UPCs across vintages.
- **Restrict, don't cascade, deletes** of anything with history: wine with
  lots/tastings, lot with tastings, storage unit holding lots, grape in use →
  409 with counts. Blend rows *do* cascade with their wine.
- **A tasting's lot must belong to the same wine**: enforced by a composite FK
  `(bottle_lot_id, wine_id) → bottle_lots(id, wine_id)` plus a pre-flush check.
- **Timestamps are naive UTC** (SQLite has no tz type); serialized with `Z`.
- **Every rule twice where possible**: Python validators for good messages,
  DB constraints so bad data can't arrive another way. Tests prove both.

### Text & search
- Unicode end to end; stored and returned exactly as entered (JSON sends
  "Château", not `"Ch\u00e2teau"`).
- Search/filter ignore **case and accents** via a `fold()` SQL function
  (NFKD, drop combining marks, casefold) registered on every connection —
  SQLite's `LIKE`/`NOCASE` fold only ASCII.
- The wine search (Cellar page and `GET /wines?q=`) matches **each word**
  anywhere in producer, name, region, country, a grape or the vintage, so
  "ridge 2019" finds the Ridge 2019 (10.2).
- Duplicate names ignore case across all of Unicode ("GRÜNER VELTLINER" =
  "Grüner Veltliner") but **accents count** ("Rose" ≠ "Rosé"). Confirmed as
  wanted.

### Auth & security
- **Protected by default**: every `/api` route needs login unless marked
  `@public`; a guard test pins the public set and probes every other route.
- **Changing the password logs out every device** (session stores an HMAC
  fingerprint of the password hash).
- **Login rate limit counts failures only** (5/min, 20/h per IP); while limited,
  even the right password is refused.
- **`PROXY_FIX_X_FOR`** (default 0) — must be **1** behind Tailscale serve or
  every device shares one rate-limit bucket; off by default so clients can't
  spoof `X-Forwarded-For`.
- **CSRF** for a JSON API: state-changing requests need a JSON body or
  `X-Requested-With`; with `SameSite=Lax` that blocks cross-site form posts,
  including login CSRF. Since 10.1 this covers page routes too: htmx sends
  the header on every request (`hx-headers` on `<body>`), so the login form
  and every other page form only work through htmx (a plain form post is
  403).
- **The app is called CruControl** (page titles, top bar, login page,
  home-screen name); "Cellar" is only the name of the main tab.
- **Cellar page state is the URL** (10.2): chips and sort headers are links
  (htmx-boosted into `#results`), the search box and selects submit one GET
  form; its other state rides in hidden inputs inside `#results` linked with
  `form="cellar-search"`. app.js drops empty fields from htmx GETs so URLs
  stay short.
- **Page actions re-render their partial and announce the change** (10.3):
  e.g. Opened one returns `_wine.html` and `HX-Trigger: cellar-changed`; the
  Cellar results listen for it and reload themselves. Undo is just deleting
  the tasting (the service puts the bottle back).
- **Add wine checks for a duplicate before saving** (10.4): same producer
  (folded) and vintage (NV = NV) → 409 re-render listing those wines with
  "Add the bottles to this wine" (posts the form's bottle fields to that
  wine's lots) or "It's a different wine — add it" (`confirm_new`). A live
  hint shows the same while typing. Grapes are typed by name and created on
  save if new (`varietals_by_name`, case-insensitive like the uniqueness
  rule). The last unit and rack used are kept in the session cookie.
  Region stays disabled until a country is entered; it then suggests only
  regions already used with that country (ignoring case and accents), none
  for a country not used yet.
- **The Inbox is the Add wine form with a capture beside it** (10.5):
  `_wine_form.html` takes `form_action` / `cancel_url`, and its suggestion
  lists live in `_wine_form_support.html`. Matches come from 9.2's
  `find_matches`; only `same_wine` gets the one-click add (a barcode is
  shared across vintages, so barcode + unknown vintage is "Use its details").
- **Stored timestamps are naive UTC; "today" is the server's time zone**
  (10.5): templates show them through `|local`; the container sets `TZ`
  (compose.yaml, default America/New_York) so `date.today()` agrees with the
  household's evening, not UTC's next morning. Checked in the built
  linux/amd64 image at 21:02 EST: `date.today()` 2026-11-18, UTC already the 19th.
- **`/` depends on the device** (10.7): `pages.home` serves the phone home to a
  "Mobi" user agent and the Cellar to everyone else; `pages.cellar` is always
  `/wines`. Links meaning "go home" (brand, Cellar tab, back links) use
  `pages.home`.
- **The stock count's page operations live in the counts service** (10.6):
  `step`, `place` and `found_here` turn −, + and Found one here into 9.3's
  change records (each one transaction; the first starts the count), and
  `wine/services/locations.py` builds the page's view of one unit with the
  open count laid over it. Every button re-renders `#locations`; the unit
  rides along in its `hx-vals`, and fragment responses carry the flash
  messages out of band.
- **Every wine has a country** (0010): NOT NULL in the database, required by
  the model validator, `POST /wines` and Inbox processing (`wine.country`),
  and PATCH can't clear it. Region stays optional. The migration refuses to
  run while any wine lacks one and lists them, rather than guessing.
- **Pages are protected by default** like the API (10.1): signed-out page
  visits redirect to `/login?next=…` (`next` must be a path on this site);
  signed-out htmx calls get 401 + `HX-Redirect`. The login page and
  `POST /api/v1/auth/login` share one rate-limit budget (`shared_limit`).

### Inventory behavior
- **Tasting consumes a bottle atomically**: the decrement runs in SQL
  (`quantity = quantity - 1`), so two devices can't both take the last bottle;
  the loser hits the `quantity >= 0` CHECK → 409. Tested with two sessions.
- Lot choice: explicit → only stocked lot → 400 listing choices → none stocked
  logs without a lot. `consume: false` = tasted elsewhere.
- **A tasting's date can be unknown** (9.1, for bottles a stock count marks as
  drunk): omitted `date` → today, explicit `null` → unknown (POST and PATCH).
  Undated tastings sort after dated ones (`nulls_last()`).
- **Inbox captures** (9.2) are a separate table, not draft wines. OCR runs on
  first open and is cached (failures aren't). Processing builds the wine and
  lot with the same `build_wine` / `build_lot` the normal endpoints use, all
  in one commit; the photo file is reused as the label photo, never copied.
  Inbox bottles are reported beside the totals, never inside them.
- **Stock counts** (9.3) are a server-side draft of differences (missing /
  extra / placed), applied in one transaction at finish. A lot's
  `unaccounted_qty` holds bottles still being looked for after a count; it's
  outside `quantity` and value, and reported separately.
- **Drink status** (`unknown / not_ready / ready / drink_soon / past`) is
  year-granular; horizon is the `drink_soon_years` setting (default 1). The
  SQL filter is a twin of the Python function; a test checks they agree for
  every window shape and horizon.
- Dashboard alerts reuse the inventory search, so the two can't disagree.
- **Follow-up flag** (11.3): `wines.follow_up_at` (naive UTC; NULL = not
  flagged), set and cleared from the wine page, the side panel and the phone
  view (`POST /wines/<id>/follow-up`, `flag=1|0`); flagging again keeps the
  first date. The Cellar's "Flagged" chip (`flagged=1`) counts with the other
  filters like any chip and hides at 0; flagged rows show ⚑. Not editable
  through `PATCH /wines` (read-only `follow_up_at` in the API). A merge keeps
  it if any merged wine was flagged.

### Photos & OCR & barcodes
- Every upload is decoded and re-encoded: EXIF rotation applied, EXIF/GPS
  stripped, ≤1600 px JPEG, random UUID name; HEIC via pillow-heif; >50 MP
  refused (decompression bombs); 16 MB request cap.
- Responses expose `label_photo_url` / `photo_url`, never paths; only
  generated names are served.
- File ordering: new file written → DB commit → old file deleted; new file
  removed if the commit fails.
- OCR returns raw text + a vintage guess (vintage words in several languages,
  founding years ignored, O→0 / l→1 fixed). Never stores the image.
- Barcode: check digit verified before any network call; UPC-A and EAN-13 of
  the same product are one cache key; own cellar first (no quota used);
  hits cached 180 days, misses 30; failures not cached.
- **The Add/Edit form's photo is resized in the browser, then rides along
  with the form** (10.4): `wine_form.js` makes a 1600px JPEG (falls back to
  the original when the browser can't decode it, e.g. HEIC outside Safari;
  the server converts those), swaps it into the file input, and sends it to
  `/ocr/label` at once so the text is beside the form while typing. The photo
  is attached after the wine commits; if it can't be read, the wine is still
  saved and a warning is flashed.
- **Capture reads the barcode on the phone, from the photo** (10.8):
  zxing-wasm 3.1.6 (ZXing C++ as WebAssembly, reader-only ES build + 1 MB
  wasm, MIT) is vendored and loaded on the first photo, with `locateFile`
  pointed at our copy instead of its default CDN. Chosen over the pure-JS
  `@zxing/library` port for still photos, and because iOS Safari has no
  `BarcodeDetector`. EAN-13/8 and UPC-A/E only. It tries the resized photo,
  then the original; no barcode (or no reader) is fine, the field stays empty.
  Save is disabled while a photo is being prepared. `POST /capture` errors go
  to `#flash` so the form and its chosen photo survive. Location is shared
  with the Add form's remembered one; bottles carry over until Save and finish.

### Backup & integrity
- Backups are SQLite online-backup copies, integrity-checked, hashed, recorded
  in `backups/manifest.json`; retention 48 recent / 30 daily / 12 monthly.
- **"Unchanged" means same content fingerprint** (hash of schema + every row),
  not same bytes — SQLite copies of identical data differ in header counters.
- Startup check runs **before migrations**; a damaged *or missing* DB with
  backups is restored automatically; damaged files are kept, never deleted.
- **`RESTORE_FAILED` marker** when nothing is restorable: later starts refuse
  until a person removes it, so a missing DB is never mistaken for a fresh
  install.
- Problems are queued in `logs/pending-alerts.jsonl` (not the DB, which may be
  the broken part) and cleared only after an email is sent successfully.
- `ALERT_EMAIL` env is the fallback recipient for when the DB can't be read.

---

## 6. Changes from the original task plan

| Planned | What happened | Why |
|---|---|---|
| Flask-Migrate | Plain Alembic + own `flask db` group (0.2) | Flask-Migrate needs Flask-SQLAlchemy; models/services must work without Flask. |
| `@login_required` per blueprint | Protected by default + `@public` (2.1) | Can't forget to protect a new endpoint. |
| 4.2 drink-window logic | Built inside 3.2 | Wine detail needed it; no placeholder. |
| — | `consume: false` on tastings (3.4) | Gap in the plan: tasting a wine without using a cellar bottle. |
| DELETE tasting → 204 | 200 with the restored lot | Client can update its bottle count without another request. |
| `in_stock` default true | `true / false / any` (4.1) | "false" alone was ambiguous. |
| Entrypoint: upgrade → integrity → gunicorn | integrity → upgrade → (send-pending) → gunicorn (6.2/7.2) | Never migrate a damaged file; restored backups may need upgrading. |
| — | `python -m wine.alerts send-pending` (7.2) | A restore shouldn't wait a week for the digest. |
| test-email in 7.1, mail sender in 7.2 | Sender built in 7.1 | The endpoint needed it. |
| — | GET-by-id for varietals, storage units, lots, tastings | Natural for clients; cheap. |
| — | Possible duplicates page (11.1) | Real data arrived (100+ bottles, 2026-11-22) with the same wines typed different ways; see TASKS.md 11.1. The live database now holds real data: never recreate it, and migrations must keep every row. |
| — | Edit a lot from the wine page (after 10.9) | No web UI could move a lot (e.g. one added with no location) or correct its count or price; only the API's `PATCH /lots/<id>` could. Each lot's **Edit** opens the lot form inline (`/wines/<id>/lots/<lot>/edit`); blank fields clear, quantity can go to 0. |

---

## 7. Bugs and gotchas found along the way

Things that cost time or would have bitten in production — worth remembering.

- **Test fixture hid a real class of bugs** (3.2): a `session` fixture held an
  app context open, so the Flask test client reused it — every request in a
  test shared one DB session and per-request teardown never ran. A failed
  PATCH appeared to persist. Fix: the fixture uses a standalone session. Rule:
  **never hold an app context open in a test that also makes requests.**
- **SQLAlchemy 2.x doesn't cascade new objects into the session through a
  backref** (3.3): `BottleLot(wine=wine)` isn't in the session until
  `session.add()`; an autoflush in between warns. Add new objects first.
- **`Result.tuples()` is deprecated in SQLAlchemy 2.1** (3.1); rows unpack
  directly. Warnings-as-errors caught it immediately — keep that setting.
- **`@validates` sees SQL expressions too** (3.4): `quantity = quantity - 1`
  must pass the quantity validator; the DB CHECK guards the result.
- **A Pydantic field named `date` shadows the `date` type** in the class body
  (3.4). Use `import datetime as dt` and `dt.date`.
- **Strict Pydantic rejects ISO date strings from a parsed dict** (3.2) but
  accepts them when validating raw JSON — so `parse_body` validates
  `request.get_data()`.
- **Flask's default JSON date format is RFC 822** ("Wed, 21 Oct …"); responses
  go through Pydantic `model_dump(mode="json")` for ISO.
- **Flask's test client sends `Secure` cookies over plain http**; a real
  browser won't — hence `SESSION_COOKIE_SECURE=false` for local dev.
- **SQLite `NOCASE` / `LIKE` only fold ASCII** (1.1, 4.1) → `str.casefold()`
  for duplicate checks, `fold()` for search.
- **CSRF check vs. 405** (2.2): a body-less POST to a GET-only route got 403
  instead of 405; both the CSRF and login checks now step aside on routing
  errors.
- **Rate limiter memory storage is shared across test apps** → reset in the
  `app` fixture; it also warns unless `storage_uri="memory://"` is explicit.
- **`send_from_directory` responses must be closed in tests** or Python warns
  about an unclosed file (5.1).
- **Backup skip-if-unchanged can't compare bytes** (6.1) — see fingerprints.
- **A deleted photo must count as a manifest change** (6.1): the skip path
  only saved the manifest when photos were *added*.
- **Year regex vs. OCR slips** (5.2): "l995" needed `l`/`I` allowed as the
  first digit too.
- **Generated test data must respect validators**: e.g. vintages > next year
  are (correctly) rejected; one perf test generated 2029.
- **`docker run --env-file` keeps quotes; Compose and dotenv strip them**
  (8.1). `APP_PASSWORD_HASH='…'` reached the app with literal quotes, the hash
  check raised, and login returned 500. Config now strips one pair of matching
  quotes (`wine.config.env()`), and a malformed hash is a clear 503
  `auth_misconfigured`.
- **Arbitrary container uid has no home dir** (8.1): gunicorn 26 tried to create
  `/.gunicorn`. The image sets `HOME=/tmp`.
- **Tailscale's container gives an interactive login only 60 seconds** (8.2),
  then exits and restarts with a *new* link — approving the old one does
  nothing. Use an auth key (`TS_AUTHKEY`). Also: HTTPS Certificates must be
  enabled in the tailnet's DNS settings or `*.ts.net` HTTPS can't work.
- **Synology ACLs follow files into the image** (8.3): everything extracted
  into the shared folder gets a DSM ACL (`-rwxrwxrwx+`), the build copies it,
  and the DSM kernel enforces it inside the container — tini failed with
  `exec entrypoint.sh: Permission denied` despite mode 755. `chmod` strips the
  ACL, so the Dockerfile chmods `/app` and the entrypoint explicitly. Same
  trick on the host: `chmod 600` turned `config/.env` from `-rw-rw-rw-+` into a
  real owner-only file. `SECRET_KEY` also blocks every `flask` command, so
  `set-password` on the Mac needs `SECRET_KEY=unused` in front.
- **Pillow's built-in font has no accented glyphs** — an OCR check that read
  "CHXTEAU" was the test image, not Tesseract. Use a real TTF for such tests.
- **A column default also fires for an explicit `None`** (9.1): SQLAlchemy
  treats `TastingEvent(date=None)` as "not set" and applies `default=`. So
  "today" moved into `TastingEvent.__init__` (`kwargs.setdefault`), which
  leaves an explicit `None` alone.
- **`date: Mapped[date | None]` in a model breaks** (9.1): in a class body an
  annotated assignment evaluates the right-hand side and assigns it *before*
  evaluating the annotation, so `date` there is the column and `date | None`
  calls the column's `|` operator. Use `dt.date` (`import datetime as dt`).
- **SQLite DDL isn't transactional here** (0009): the driver commits each
  `CREATE` / `DROP` on its own, so a migration that fails halfway leaves
  partial state behind (a stray `_alembic_tmp_*` table, say). Test every
  migration both ways against a database with data before deploying.
- **A parent table can't be rebuilt with foreign keys on** (0009): rebuilding
  `bottle_lots` (batch mode) drops it while tastings point at it → FOREIGN
  KEY constraint failed. `PRAGMA defer_foreign_keys` doesn't help: it's
  cleared before the rebuild runs, see above. So 0009 uses plain
  `ADD COLUMN` / native `DROP COLUMN` (SQLite 3.35+), and `unaccounted_qty`
  has no DB CHECK, because a column used by a CHECK can't be dropped without
  a rebuild. `test_0009_up_and_down_with_tastings_present` guards it.
  0010 needed a real rebuild of `wines` (NOT NULL), so it follows SQLite's
  own procedure instead: foreign keys off, rebuild, `PRAGMA
  foreign_key_check`, and back on.
- **`PRAGMA foreign_keys` is silently ignored inside a transaction** (0010):
  the rebuild's row copy opens one, so switching foreign keys back on inside
  the migration did nothing, and the migration's pooled connection went back
  to the app with them *off* (delete-protection tests stopped raising).
  `migrations/env.py` now turns them on after the commit and refuses to go
  on if that didn't work; `test_0010_…` checks the app's session afterwards.
- **SQLite batch migrations rebuild the table** (0007): Alembic copies rows and
  re-creates constraints from reflection. Checked the CHECK and composite FK
  survive both ways; `test_0007_keeps_tastings_and_constraints` guards it.

- **Date inputs on iPad/iPhone Safari** ignore `width` and render taller with
  the date centred (the lot form's Bought field spilled into From). Fixed with
  `appearance: none` on `input[type=date]` and a left-aligned
  `::-webkit-date-and-time-value` (`app.css`).

---
- **Test-only routes go in a fixture** (10.1): Flask refuses `app.get(...)`
  once the app has handled a request, and `auth_client` already has (it logs
  in). Register them in an `app` fixture override, as `tests/test_app.py` and
  `tests/test_pages.py` do. Routes outside `/api/` now also need a login.
- **Form inputs need `min-width: 0`** (10.4): a text input's intrinsic width
  (~20 characters) overflows a narrow grid cell, so the phone form scrolled
  sideways until `.field input` got `min-width: 0; width: 100%`.
- **The container ran in UTC** (found in 10.5): an evening capture showed
  tomorrow's date, and anything defaulting to "today" (Opened one, purchase
  dates, the future-date check on tastings) would have rolled over after
  7–8 pm in New York. Fixed with `TZ` + `tzdata` in the image.
- **A CountChange built with `lot=` has no `lot_id` until a flush** (10.6),
  so `tallies()` missed it within the same transaction and `found_here`'s
  "placed" check saw no missing bottle. `_append_change` sets both.
- **`.rack` is the Locations rack card** (10.6), and it's global: a
  `class="rack"` anywhere else gets its border (10.7's phone view did).
- **`.stepper` is the Locations count control** (10.6), global like `.rack`:
  10.8's bottle stepper first reused the name and got its border (and would
  have restyled Locations). It's `.bottle-stepper`.
- **The phone bottom bar covered the end of every page** (found in 10.8):
  `main { padding: … }` came after the media query's `padding-bottom`, so the
  room for the bar was overridden; 10.7's pages were just short enough not to
  show it. The phone rule now follows the general one.
- **`app.js` ran twice on pages with their own script** (found in 10.8):
  base.html loads `app.js?v=…` but `wine_form.js` / `capture.js` import
  `./app.js`, a different URL and so a second module, doubling every
  listener. An import map in base.html points `/static/app.js` at the
  versioned URL.
- **A batch migration on `wines` breaks foreign keys** (11.3): its
  downgrade first used `batch_alter_table(...).drop_column`, which rebuilds
  the table, and lots/tastings pointing at it failed `FOREIGN KEY constraint`
  (0010 turns the pragma off to rebuild safely). 0012 uses plain
  `ADD COLUMN` / `DROP COLUMN` (SQLite 3.35+) instead.
- **htmx logs every 4xx as a console error** (10.4), including the deliberate
  409 "you already have this wine" and 422 form re-renders. Not a bug.

## 8. Deployment: what's built and what 8.2 – 8.3 must get right

- **Image (done, 8.1)**: `python:3.12-slim` + Tesseract with eng, fra, deu,
  ita, spa, por (`OCR_LANGS`), tini as PID 1, non-root (uid 1000 by default;
  any uid works), `HOME=/tmp`, `/data` volume, HEALTHCHECK on
  `/api/v1/health`. Code is copied to `/app` and run from there, **not
  pip-installed**, because `migrations/` sits beside the package. Deps from
  pinned `requirements.txt`. ~490 MB. Verified on arm64 and, emulated, on
  linux/amd64 (the DS225+).
- **Entrypoint (done, `docker/entrypoint.sh`)**:
  1. `python -m wine.integrity startup` — on failure, send queued alerts and
     `exec python -m wine.maintenance_page` (503 for everything; healthcheck
     goes unhealthy) instead of crash-looping.
  2. `flask --app wine db upgrade`
  3. `flask seed-varietals` — only when the check reported a **fresh** install.
  4. `python -m wine.alerts send-pending` (non-fatal)
  5. `gunicorn` on `$BIND` (default `0.0.0.0:8000`), `$WEB_WORKERS` (2),
     90 s timeout (OCR can take 30 s).
- **Compose + Tailscale (done, 8.2)**: `deploy/compose.yaml`. Compose
  variables in `deploy/.env` (`WINE_ROOT`, `PUID`/`PGID`, `TS_AUTHKEY`,
  `TS_HOSTNAME`); app settings in `${WINE_ROOT}/config/.env`. Run from
  `deploy/`: `docker compose up -d --build`. Tested on the Mac with
  `WINE_ROOT=./local` (git-ignored) — that created a **`wine` machine** on the
  tailnet: before deploying to the NAS, `docker compose down` here and delete
  that machine (and `deploy/local/tailscale/`) so the NAS can take the name.
  The local test uses a throwaway password; the NAS gets a real one.
- **Env** (`/volume1/WineInventory/config/.env`): `SECRET_KEY`,
  `APP_PASSWORD_HASH='…'` (keep the single quotes — the hash contains `$`),
  `DATA_DIR=/data`, `SESSION_COOKIE_SECURE=true`, **`PROXY_FIX_X_FOR=1`**,
  `SMTP_*`, **`ALERT_EMAIL`**.
- **Tailscale sidecar**: `TS_USERSPACE=true`, `TS_SERVE_CONFIG`
  (`deploy/tailscale-serve.json`) for HTTPS 443 → `127.0.0.1:8000` (HTTPS is
  required for camera access in the barcode scanner), state in a bind mount,
  `TS_AUTH_ONCE=true`. The NAS itself doesn't join the tailnet (no Synology
  Tailscale package needed) — only the sidecar, which exposes just HTTPS 443 —
  so DSM stays off the tailnet and no ACL work is required for that.
- **8.3 runbook: `DEPLOY.md`.** `app/` on the NAS is a git clone pulled with a
  read-only GitHub deploy key (was `git archive | ssh … tar -x` until
  2026-11-19); updates are `deploy/deploy.sh` (pull, backup, rebuild, wait
  for healthy), run as `patrick`, not root; image built on the NAS with
  `docker compose up -d --build`; password hash generated on the Mac;
  scheduled tasks call `docker exec wine-inventory-app-1 …`.
- **DSM Task Scheduler (root)**:
  - hourly: `docker exec <app> sh -c 'python -m wine.backup; python -m wine.alerts send-pending'`
  - weekly: `docker exec <app> python -m wine.alerts weekly`
- **Storage**: create the `WineInventory` shared folder **with Btrfs data
  checksum enabled** (can't be turned on later); daily Snapshot Replication;
  monthly Data Scrubbing. **Hyper Backup off the NAS: skipped for now**
  (decided 2026-10-26 during 8.3) — every copy, backups included, is on the
  NAS's own disks. To add later: `DEPLOY.md` §9 step 3.
- **Manual recovery** if `RESTORE_FAILED` appears: `DEPLOY.md` §13. Prefer a
  verified copy from `data/backups/` over a snapshot of the live file (a
  snapshot can catch it mid-write). Damaged files are kept as
  `wine.db.corrupt-<timestamp>*`.
- **Restore drill** (8.3's done-when): stop the app, corrupt `wine.db`, start,
  confirm the automatic restore and the alert email.
- Gunicorn runs 2 workers → rate-limit ceilings are effectively per worker
  (up to double). Acceptable for a household; revisit only if exposed.

---

## 9. Known limitations / ideas for later

- **No off-site copy yet**: Hyper Backup was skipped during 8.3, so theft,
  fire or losing the NAS loses everything. Setting it up later takes a few
  minutes: `DEPLOY.md` §9 step 3.
- Barcode hit rates will be low for boutique wines (by design, best effort);
  UPCitemdb trial is ~100 lookups/day.
- OCR is raw text + vintage guess only; no field parsing (out of scope).
- Sorting with accents uses SQLite's default ordering (no locale collation).
- Rate limiter storage is in memory: resets on restart, per worker.
- `drink_status` ignores the vintage; windows must be entered (the UI could
  suggest defaults per type/region later).
- Settings validation is deliberately loose for email; the test-email button
  is the real check.
- UI decisions (2026-11-16, `DESIGN.md` "User Interface"): Jinja pages read
  through `services/`, with htmx swapping server-rendered fragments for
  in-place updates (display code only in Jinja; testable with the Flask test
  client); the JSON API from JS only for camera, upload and barcode work.
  Chosen over all-JSON-from-JS, which would have meant rendering every
  changing piece twice (Jinja and JS). Laptop-first table
  for ~500 wines; the phone is for "Opened one" and quick label capture.
- Captures live in their own table rather than as draft wines, so wine
  validation, queries, the dashboard and alerts stay untouched.
- Stock counts are server-side drafts stored as differences, not absolute
  counts, so tastings logged mid-count still add up when it's finished.
