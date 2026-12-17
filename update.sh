#!/bin/bash
# Pulls the latest version from GitHub and restarts the server when something changed.
# Runs as root from klootschiet-standen-update.timer; git runs as the owner of the folder.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
OWNER="$(stat -c %U "$DIR")"
git_as_owner() { runuser -u "$OWNER" -- git -C "$DIR" "$@"; }

git_as_owner fetch --quiet --tags origin
LOCAL="$(git_as_owner rev-parse HEAD)"
REMOTE="$(git_as_owner rev-parse '@{u}')"
[ "$LOCAL" = "$REMOTE" ] && exit 0

# The Pi is a kiosk: local edits are not kept, GitHub is leading.
git_as_owner reset --hard --quiet '@{u}'
chmod +x "$DIR"/*.sh
systemctl restart klootschiet-standen
echo "Bijgewerkt van ${LOCAL:0:7} naar ${REMOTE:0:7}"
