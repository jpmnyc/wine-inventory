#!/bin/sh
# Container start-up (TASKS.md 8.1). Order matters:
#   1. integrity check (never migrate or serve a damaged database)
#   2. migrations (a restored backup may be on an older schema)
#   3. seed grapes on a brand-new install only
#   4. email any queued alerts (e.g. "restored from backup") — non-fatal
#   5. hand over to gunicorn
set -eu
cd /app

if ! status=$(python -m wine.integrity startup); then
    echo "$status" >&2
    echo "Startup integrity check failed; serving the maintenance page." >&2
    python -m wine.alerts send-pending || true
    exec python -m wine.maintenance_page
fi
echo "$status"

flask --app wine db upgrade

case "$status" in
    *": fresh"*) flask --app wine seed-varietals ;;
esac

python -m wine.alerts send-pending || echo "Could not send queued alerts (will retry hourly)." >&2

exec gunicorn \
    --bind "${BIND:-0.0.0.0:8000}" \
    --workers "${WEB_WORKERS:-2}" \
    --timeout 90 \
    --graceful-timeout 20 \
    --access-logfile - \
    --error-logfile - \
    "wine:create_app()"
