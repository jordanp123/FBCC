#!/usr/bin/env bash
# Install the FBCC Quadlet + auto-update units for the CURRENT (rootless) user.
# Copies units into the user's systemd/Quadlet directories and reloads. Safe to
# re-run after editing any unit or pulling new versions.
#
#   ./deploy/install.sh
#
# Then follow the "Next steps" it prints (create the tunnel secret, enable
# linger, start the services, enable the timer).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

QUADLET_DIR="${HOME}/.config/containers/systemd"
UNIT_DIR="${HOME}/.config/systemd/user"
BIN_DIR="${HOME}/.local/bin"

mkdir -p "$QUADLET_DIR" "$UNIT_DIR" "$BIN_DIR"

echo "==> Quadlet units      -> $QUADLET_DIR"
install -m 0644 "$REPO_DIR"/deploy/quadlet/*.network   "$QUADLET_DIR"/
install -m 0644 "$REPO_DIR"/deploy/quadlet/*.build     "$QUADLET_DIR"/
install -m 0644 "$REPO_DIR"/deploy/quadlet/*.container "$QUADLET_DIR"/

echo "==> Timer + service    -> $UNIT_DIR"
install -m 0644 "$REPO_DIR"/deploy/systemd/fbcc-update.service "$UNIT_DIR"/
install -m 0644 "$REPO_DIR"/deploy/systemd/fbcc-update.timer   "$UNIT_DIR"/

echo "==> Update script      -> $BIN_DIR"
install -m 0755 "$REPO_DIR"/deploy/bin/fbcc-update.sh "$BIN_DIR"/

echo "==> systemctl --user daemon-reload"
systemctl --user daemon-reload

cat <<EOF

Installed. Next steps (rootless, run as this user):

  1. Create the tunnel-token secret once (from your existing .env):
       set -a; . "$REPO_DIR/.env"; set +a
       printf '%s' "\$TUNNEL_TOKEN" | podman secret create fbcc-tunnel-token -

  2. Let the services run without an active login session:
       loginctl enable-linger "\$USER"

  3. Build the image and start both containers:
       systemctl --user start fbcc-website.service cloudflared.service

  4. Turn on daily auto-updates:
       systemctl --user enable --now fbcc-update.timer

  Check:  systemctl --user status fbcc-website cloudflared
  Logs:   journalctl --user -u fbcc-website -u cloudflared -f
EOF
