# Deploying to the Synology DS225+

Step-by-step runbook for task 8.3: get the app running on the NAS, reachable
at `https://wine.<tailnet>.ts.net`, backed up, and proven to recover. Follow
the sections in order the first time; sections 9–11 are for later.

Background and the reasons behind each choice: `DESIGN.md` (hosting,
backups), `NOTES.md` §8 (deployment hand-off).

**What ends up where**

```
/volume1/WineInventory/          shared folder (Btrfs, data checksum ON)
├── app/                         the code (this repo), incl. deploy/.env
├── config/.env                  app settings: secret key, password hash, SMTP
├── data/                        database, photos, backups, logs  (/data in the app)
└── tailscale/                   Tailscale node state
```

Two containers run from `app/deploy/compose.yaml`: **tailscale** (joins your
tailnet as `wine`, terminates HTTPS) and **app** (gunicorn, reachable only
through the tailscale container). Nothing is exposed on your LAN or router.

---

## 0. Before you start

- [ ] DSM 7.2 on the DS225+, a Btrfs storage volume (`/volume1`).
- [ ] You know your DSM admin username (below: `patrick`) and the NAS's LAN
      address (below: `nas.local` — substitute the IP if that doesn't resolve).
- [ ] **Free the `wine` name on your tailnet.** The Mac test run (8.2)
      registered a `wine` machine. On the Mac, in the repo:
      ```sh
      docker compose -f deploy/compose.yaml down
      rm -rf deploy/local/tailscale
      ```
      Then delete the **wine** machine at
      <https://login.tailscale.com/admin/machines> (⋯ → Remove).
- [ ] Tailnet settings (already done in 8.2): **MagicDNS** and **HTTPS
      Certificates** enabled at <https://login.tailscale.com/admin/dns>.
- [ ] A **reusable, non-ephemeral auth key** from
      <https://login.tailscale.com/admin/settings/keys> (the one in your local
      `deploy/.env` works if it hasn't expired).

## 1. Create the shared folder (data checksum!)

1. **Control Panel → Shared Folder → Create → Create Shared Folder.**
2. Name: `WineInventory`, location: Volume 1. Hide it from "My Network Places"
   if you like. Skip encryption (the app must read it unattended).
3. On the advanced settings step, tick **Enable data checksum for advanced
   data integrity**. ⚠️ This can only be chosen now, not added later — it's what
   lets DSM detect silent disk corruption (and repair it on a 2-disk volume).
4. Permissions: your admin user **Read/Write**.

## 2. Turn on SSH and install Container Manager

1. **Control Panel → Terminal & SNMP → Terminal**: tick **Enable SSH
   service** (port 22). You can turn it off again after setup; re-enable it
   for updates (section 12).
2. **Package Center**: install **Container Manager**.
3. From the Mac, check you can log in and Docker works:
   ```sh
   ssh patrick@nas.local
   sudo docker version            # asks for your DSM password
   sudo docker compose version    # if this fails, use `sudo docker-compose` below instead
   id                             # note uid and gid, e.g. uid=1026(patrick) gid=100(users)
   ```

## 3. Folder layout and ownership

On the NAS (SSH session):

```sh
cd /volume1/WineInventory
sudo mkdir -p app config data tailscale
sudo chown -R patrick:users app config data      # your user/group from `id`
sudo chmod 700 config                            # secrets live here
```

`tailscale/` stays owned by root (the Tailscale container runs as root).

## 4. Put the code on the NAS

`app/` is a git clone of the repo, pulled over SSH with a read-only deploy
key. Run all of this **as yourself** (`patrick`), not root or `sudo`: the key
and SSH config must be in your home folder, and `app/` belongs to you.
(If `~/.ssh` can't be created: Control Panel → User & Group → Advanced →
Enable user home service.)

```sh
ssh patrick@nas.local
ssh-keygen -t ed25519 -f ~/.ssh/github_wine -N ''
cat ~/.ssh/github_wine.pub
```

Add that line on GitHub: **jpmnyc/wine-inventory → Settings → Deploy keys →
Add deploy key** (leave write access off). Then:

```sh
cat >> ~/.ssh/config <<'END'
Host github.com
  IdentityFile ~/.ssh/github_wine
  IdentitiesOnly yes
END
chmod 600 ~/.ssh/config
ssh -T git@github.com          # answer "yes"; it greets you by repo name

cd /volume1/WineInventory/app
git init -b main
git remote add origin git@github.com:jpmnyc/wine-inventory.git
git fetch origin
git reset --hard origin/main
git branch -u origin/main
```

`init` + `reset` instead of `clone` because `app/` already exists (and holds
`deploy/.env`, which git ignores). Git comes from DSM's Git Server package.

## 5. App settings: `config/.env`

Prepare the values on the **Mac** (the hash is portable), then write the file
on the NAS.

1. **Secret key:**
   ```sh
   python3 -c "import secrets; print(secrets.token_hex(32))"
   ```
2. **Password hash** — pick the household password (8+ characters):
   ```sh
   SECRET_KEY=unused .venv/bin/flask --app wine set-password
   ```
   (The app refuses to start without a `SECRET_KEY`; the hash doesn't use it,
   so any placeholder works here.) Copy the printed `APP_PASSWORD_HASH='…'` line exactly, quotes included.
3. **Email** (alerts and the weekly digest). Common choices:
   | Provider | SMTP_HOST | SMTP_PORT | SMTP_USERNAME | SMTP_PASSWORD |
   |---|---|---|---|---|
   | Gmail | `smtp.gmail.com` | 587 | your Gmail address | an [app password](https://myaccount.google.com/apppasswords) (needs 2-step verification) |
   | iCloud | `smtp.mail.me.com` | 587 | your iCloud address | an [app-specific password](https://account.apple.com) |
4. On the NAS, create `/volume1/WineInventory/config/.env` (e.g.
   `vi /volume1/WineInventory/config/.env`):
   ```sh
   SECRET_KEY=<from step 1>
   APP_PASSWORD_HASH='<from step 2, keep the quotes>'

   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USERNAME=you@gmail.com
   SMTP_PASSWORD=<app password>
   SMTP_FROM=Wine Inventory <you@gmail.com>
   ALERT_EMAIL=you@gmail.com
   ```
   `DATA_DIR`, `SESSION_COOKIE_SECURE`, `PROXY_FIX_X_FOR` and `BIND` are set
   by `compose.yaml` — don't add them here. `TZ` defaults to
   `America/New_York` there (what "today" means for tastings, purchases and
   captures); put `TZ=...` in `deploy/.env` only to change it.
5. `chmod 600 /volume1/WineInventory/config/.env`

## 6. Compose settings: `app/deploy/.env`

On the NAS:

```sh
cd /volume1/WineInventory/app/deploy
cp .env.example .env
chmod 600 .env
vi .env
```

Set:

```sh
WINE_ROOT=/volume1/WineInventory
PUID=1026          # your uid from `id`
PGID=100           # your gid from `id`
TS_AUTHKEY=tskey-auth-...
TS_HOSTNAME=wine
```

## 7. Build and start

```sh
cd /volume1/WineInventory/app/deploy
sudo docker compose up -d --build      # first build: several minutes on the DS225+
sudo docker compose logs -f app        # Ctrl-C to stop following
```

Expect, in the app log:

```
integrity startup: fresh
Database upgraded to head.
Added 43 varietals (43 total).
... Listening at: http://127.0.0.1:8000
```

Check Tailscale joined:

```sh
sudo docker compose exec tailscale tailscale status | head -3
```

Then, from the Mac or a phone with Tailscale on:

- <https://wine.<tailnet>.ts.net/api/v1/health> → `{"status": "ok"}`
- Log in with the household password at <https://wine.<tailnet>.ts.net>.

Send a test email (proves SMTP and `ALERT_EMAIL` before you rely on them):
**Settings → Alert email**, Save, then **Send a test email**. (The button is
disabled until `SMTP_HOST` and `SMTP_FROM` are set in `config/.env`.)

Both containers have `restart: unless-stopped`, so they come back after a
NAS reboot or DSM update. Container Manager's **Container** list shows them
(the project was created from the command line, so it may not appear under
**Project** — that's fine).

## 8. Scheduled jobs (DSM Task Scheduler)

**Control Panel → Task Scheduler → Create → Scheduled Task → User-defined
script.** For each task: **General** → user **root**; **Task Settings** →
tick **Send run details by email** and **Send run details only when the
script terminates abnormally** (uses DSM's notification email, set under
Control Panel → Notification).

| Task name | Schedule | Script |
|---|---|---|
| Wine backup | Daily, **repeat every hour**, from 00:05 | `/usr/local/bin/docker exec wine-inventory-app-1 sh -c 'python -m wine.backup; python -m wine.alerts send-pending'` |
| Wine weekly digest | Weekly, Sunday 09:00 | `/usr/local/bin/docker exec wine-inventory-app-1 python -m wine.alerts weekly` |

Run each once by hand (select → **Run**) and check:

```sh
ls /volume1/WineInventory/data/backups            # wine-YYYYMMDD-HHMMSS.db + manifest.json
tail /volume1/WineInventory/data/logs/backup.log
tail /volume1/WineInventory/data/logs/alerts.log
```

The weekly digest only emails when there's something to report; turn on
`digest_when_empty` in settings if you want a weekly "all good".

## 9. Snapshots, scrubbing and an off-site copy

1. **Snapshot Replication** (install from Package Center) → **Snapshots** →
   select `WineInventory` → **Settings** → schedule **daily**, keep e.g. 30.
   Undoes mistakes (deleted photos, a bad import) for the whole folder.
   Restore the *database* from `data/backups/` rather than from a snapshot:
   those copies are verified, while a snapshot can catch the live file mid-write.
2. **Storage Manager → Storage Pool → Data Scrubbing → Schedule**: monthly.
3. *(Skipped for now during 8.3 — see `NOTES.md` §9. Do this step whenever
   you want an off-site copy.)*
   **Hyper Backup** (Package Center) → back up the `WineInventory` shared
   folder somewhere *off* the NAS — a USB drive kept elsewhere, or a cloud
   target (e.g. Synology C2). Monthly is plenty (the data is small); enable
   **backup integrity check** in the task.

## 10. Restore drill (8.3 is done when this passes)

Proves the automatic recovery works on the real hardware, before you need it.

```sh
cd /volume1/WineInventory/app/deploy
sudo docker exec wine-inventory-app-1 python -m wine.backup      # make sure a backup exists
sudo docker compose stop app
echo "deliberately corrupted" | sudo tee /volume1/WineInventory/data/wine.db > /dev/null
sudo rm -f /volume1/WineInventory/data/wine.db-wal /volume1/WineInventory/data/wine.db-shm
sudo docker compose start app
sudo docker compose logs app | grep "integrity startup"
```

Pass when:

- [ ] the log says `integrity startup: restored — quick_check failed: …`
- [ ] the app works again at the HTTPS address, with your data
- [ ] an email "Wine inventory: database restored from backup" arrives
- [ ] `data/` contains `wine.db.corrupt-<timestamp>` (kept, never deleted)

Then delete the `wine.db.corrupt-*` file(s) and check off 8.3 in `TASKS.md`.

## 11. Give the household access

Everyone's device needs the **Tailscale** app plus the app's password.

- Simplest: sign each device into **your** Tailscale account.
- Or invite people as users (admin console → **Users → Invite**; the free plan
  includes up to 3 users), or **share** just the `wine` machine with their own
  tailnets (admin console → Machines → `wine` → ⋯ → **Share**).

**Done (2026-11-22)** by sharing the `wine` machine. On each new device:
install Tailscale, sign in with the account the share went to (one invite
covers all their devices), make sure it's Connected with **Use Tailscale DNS
settings** on, and open exactly `https://wine.<tailnet>.ts.net`. Safari's
"This website does not support connecting securely over HTTPS" means the name
didn't reach the app (wrong address, Tailscale off, or Tailscale DNS off) —
don't click Continue; the app serves HTTPS only.

Only the `wine` container is on the tailnet, and it accepts nothing but HTTPS
on 443, so sharing it doesn't expose the NAS or DSM.

Optional: point `wine.<your-domain>` at
`https://wine.<tailnet>.ts.net` with your registrar's URL forwarding
(`DESIGN.md` → Custom domain).

**Done for `wine.patrickmahoney.com`.** The domain is registered at
Squarespace but its nameservers are **Cloudflare**, so Squarespace's
forwarding settings are ignored — the redirect lives in Cloudflare
(dash.cloudflare.com → patrickmahoney.com):

1. DNS → Records: `AAAA` `wine` → `100::`, **Proxied** (a placeholder so
   Cloudflare answers for the name; nothing is served from it).
2. Rules → Redirect Rules → "wine to Tailscale app": wildcard
   `http*://wine.patrickmahoney.com/*` → `https://wine.<tailnet>.ts.net/${2}`,
   **302**, preserve query string. Deploying warns "may not be proxying
   traffic for http" — a false alarm from the `http*` pattern; ignore it.

Check: `curl -sI http://wine.patrickmahoney.com/wines/5?x=1` (and `https://`)
→ `302` with `Location: https://wine.<tailnet>.ts.net/wines/5?x=1`. Off the
tailnet the redirect still happens, but the target won't load — as intended.

---

## 12. Routine operations

**Update to a new version** — push from the Mac, then on the NAS, as
yourself (not root; the script uses `sudo` only for docker):

```sh
/volume1/WineInventory/app/deploy/deploy.sh
```

It pulls `main` (fast-forward only), takes a fresh backup if the app is
running, rebuilds and restarts (migrations run on start), and waits for the
container's health check — printing the last 50 log lines if it fails.

**Update Tailscale:** `sudo docker compose pull tailscale && sudo docker compose up -d`.

**Logs:** `sudo docker compose logs --tail 100 app`, and the files in
`data/logs/` (`backup.log`, `integrity.log`, `alerts.log`).

**Download a backup by hand:** `GET /api/v1/backup/download` (logged in) —
a zip laid out like `data/`.

**Roll back a release:** in `app/`, `git checkout task-8.1`, then in
`deploy/`, `sudo docker compose up -d --build` (`git checkout main` before
the next `deploy.sh`). If that version has an older database schema, also restore the
backup taken before the upgrade (below) — migrations only run forward on
start.

## 13. If the app shows "offline for maintenance"

The startup check found the database damaged and **no** backup that passed
verification, so it stopped rather than start empty. You'll have an email
saying so. Nothing has been deleted.

1. Stop the app: `sudo docker compose stop app`
2. Pick a good copy of the database, newest first:
   - a file in `data/backups/` — check it first (should print `ok`):
     ```sh
     sudo docker run --rm --entrypoint python \
         -v /volume1/WineInventory/data:/data wine-inventory:latest \
         -c "from wine.backup import integrity_check as c; print(c('/data/backups/wine-YYYYMMDD-HHMMSS.db'))"
     ```
     or
   - `data/wine.db` from a **Snapshot Replication** snapshot, or
   - the folder from **Hyper Backup**, or
   - `wine.db` inside a downloaded backup zip.
3. Copy it into place as `data/wine.db` (owned by your user), and delete
   `data/wine.db-wal` and `data/wine.db-shm` if present.
4. Delete the marker: `rm /volume1/WineInventory/data/RESTORE_FAILED`
5. Start: `sudo docker compose start app` and check
   `sudo docker compose logs app | grep "integrity startup"` says `ok`.

Damaged files are kept as `data/wine.db.corrupt-<timestamp>*`; delete them
once you're happy.
