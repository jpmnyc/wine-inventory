#!/bin/sh
# Update the NAS to the latest main (DEPLOY.md §12). Run as yourself, not root:
#   /volume1/WineInventory/app/deploy/deploy.sh
# Steps:
#   1. git pull (fast-forward only; app/ must be a clone, DEPLOY.md §4)
#   2. fresh backup, if the app is running
#   3. rebuild and restart (migrations run on start)
#   4. wait for the container's health check
set -eu
cd "$(dirname "$0")"

# sudo's "Password:" is your own DSM login on the NAS (the one for the DSM web
# page and for ssh), not GitHub, Tailscale or the wine app.
export SUDO_PROMPT="DSM password for %u (your NAS login, same as ssh/DSM web): "

if [ "$(id -u)" = 0 ]; then
    echo "Run as your own user; the script uses sudo only for docker." >&2
    exit 1
fi

git -C .. pull --ff-only
echo "Deploying $(git -C .. describe --tags --always)"

if [ -n "$(sudo docker compose ps -q --status running app)" ]; then
    sudo docker compose exec -T app python -m wine.backup
else
    echo "App not running; skipping the pre-update backup."
fi

sudo docker compose up -d --build

container=$(sudo docker compose ps -q app)
printf "Waiting for health check"
for _ in $(seq 36); do
    health=$(sudo docker inspect -f '{{.State.Health.Status}}' "$container")
    case "$health" in
        healthy)
            echo " ok"
            exit 0
            ;;
        unhealthy) break ;;
    esac
    printf "."
    sleep 5
done

echo " $health" >&2
sudo docker compose logs --tail 50 app >&2
exit 1
