#!/usr/bin/env bash
# Update the FBCC website and tunnel in one shot. Invoked by fbcc-update.service
# (on a daily timer) or run by hand:
#   systemctl --user start fbcc-update.service
#   # or directly:  FBCC_REPO=~/fbccwebsite ~/.local/bin/fbcc-update.sh
#
# If the rebuild fails (e.g. a bad edit), the script aborts BEFORE the container
# is touched — the currently-serving container keeps running untouched.
set -euo pipefail

REPO="${FBCC_REPO:-$HOME/fbccwebsite}"

echo "==> git pull ($REPO)"
git -C "$REPO" pull --ff-only

echo "==> rebuild website image (fbcc-website-build.service)"
# Re-runs the .build Quadlet (podman build with Pull=newer), producing a fresh
# localhost/fbcc-website:latest. A oneshot restart re-executes the build.
systemctl --user restart fbcc-website-build.service

echo "==> recreate website container from the new image"
systemctl --user restart fbcc-website.service

echo "==> auto-update registry containers (cloudflared)"
# Pulls a newer docker.io/cloudflare/cloudflared and restarts it if the digest
# changed; rolls back automatically if the new image fails to start.
podman auto-update

echo "==> prune dangling images"
podman image prune -f

echo "==> done"
