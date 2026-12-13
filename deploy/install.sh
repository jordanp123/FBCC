#!/usr/bin/env bash
# Install the FBCC Quadlet + auto-update units for the CURRENT (rootless) user.
# Copies units into the user's systemd/Quadlet directories and reloads. Safe to
# re-run after editing any unit, pulling new versions, or MOVING the repo.
#
#   ./deploy/install.sh                       # detects this checkout, asks to confirm
#   ./deploy/install.sh --yes                 # accept the detected checkout, no prompt
#   ./deploy/install.sh --repo-dir ~/FBCC     # explicit path, no prompt
#   FBCC_REPO_DIR=~/FBCC ./deploy/install.sh  # same, via the environment
#
# Why this matters: the shipped units carry the standard path %h/FBCC. Podman
# needs the build CONTEXT to be a real directory — if the checkout lives
# somewhere else the build dies with `Error: context must be a directory: ...`.
# So this script rewrites every %h/FBCC in the units it installs to the checkout
# you actually use, and prints what it wrote. Nothing to hand-edit, ever.
#
# Then follow the "Next steps" it prints (create the tunnel secret, enable
# linger, start the services, enable the timer).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# The placeholder baked into the shipped unit files (also the standard location,
# so a hand-copied unit works unmodified for a ~/FBCC checkout).
UNIT_PLACEHOLDER='%h/FBCC'

QUADLET_DIR="${HOME}/.config/containers/systemd"
UNIT_DIR="${HOME}/.config/systemd/user"
BIN_DIR="${HOME}/.local/bin"

usage() {
  sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

# ── Arguments ────────────────────────────────────────────────────────────────
BUILD_CONTEXT="${FBCC_REPO_DIR:-}"
ASSUME_YES=0
[ -n "$BUILD_CONTEXT" ] && ASSUME_YES=1

while [ $# -gt 0 ]; do
  case "$1" in
    -d|--repo-dir)
      [ $# -ge 2 ] || { echo "!! $1 needs a path" >&2; exit 2; }
      BUILD_CONTEXT="$2"; ASSUME_YES=1; shift 2 ;;
    --repo-dir=*)
      BUILD_CONTEXT="${1#*=}"; ASSUME_YES=1; shift ;;
    -y|--yes)   ASSUME_YES=1; shift ;;
    -h|--help)  usage; exit 0 ;;
    *) echo "!! unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# ── Resolving the repo / build-context directory ─────────────────────────────
expand_tilde() {
  case "$1" in
    '~')   printf '%s' "$HOME" ;;
    '~/'*) printf '%s/%s' "$HOME" "${1#\~/}" ;;
    *)     printf '%s' "$1" ;;
  esac
}

# A usable checkout is a directory holding the Dockerfile the .build unit points
# at plus the paths it COPYs — exactly what podman needs as the build context.
check_context() {
  local dir="$1"
  [ -n "$dir" ]        || { echo "!! empty path" >&2; return 1; }
  [ -d "$dir" ]        || { echo "!! not a directory: $dir" >&2; return 1; }
  [ -f "$dir/Dockerfile" ] || {
    echo "!! no Dockerfile in $dir (not an FBCC checkout?)" >&2; return 1; }
  [ -d "$dir/files" ] && [ -f "$dir/nginx.conf" ] || {
    echo "!! $dir is missing files/ or nginx.conf — the image build would fail" >&2
    return 1; }
  return 0
}

BUILD_CONTEXT="$(expand_tilde "${BUILD_CONTEXT:-}")"

if [ -z "$BUILD_CONTEXT" ] && [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ]; then
  # Interactive: offer this checkout, let the operator point elsewhere.
  while :; do
    printf '\n' >&2
    printf 'Repo checkout that holds the Dockerfile (podman build context).\n' >&2
    printf '  Detected: %s\n' "$REPO_DIR" >&2
    printf '  Standard: %s\n' "$HOME/FBCC" >&2
    read -r -p '  Path [Enter = detected]: ' answer || answer=''
    answer="$(expand_tilde "${answer:-$REPO_DIR}")"
    if check_context "$answer"; then
      BUILD_CONTEXT="$answer"
      break
    fi
  done
fi

# Non-interactive (or --yes): fall back to the checkout this script lives in.
BUILD_CONTEXT="${BUILD_CONTEXT:-$REPO_DIR}"
check_context "$BUILD_CONTEXT" || {
  echo "!! refusing to install units pointing at an unusable build context" >&2
  echo "   pass a good one:  $0 --repo-dir /path/to/FBCC" >&2
  exit 1
}
BUILD_CONTEXT="$(cd "$BUILD_CONTEXT" && pwd)"   # absolute, symlinks resolved

[ -d "$BUILD_CONTEXT/.git" ] || echo "** warning: $BUILD_CONTEXT is not a git checkout — fbcc-update.sh's 'git pull' step will fail"
case "$BUILD_CONTEXT" in
  *[[:space:]]*) echo "** warning: the path contains whitespace; systemd/Quadlet handling of that is fragile — a checkout at ~/FBCC avoids it" ;;
esac

# Prefer the %h specifier when the checkout is under $HOME, so the installed
# units stay readable and portable across users; otherwise use the literal path.
case "$BUILD_CONTEXT" in
  "$HOME")   UNIT_PATH='%h' ;;
  "$HOME"/*) UNIT_PATH="%h/${BUILD_CONTEXT#"$HOME"/}" ;;
  *)         UNIT_PATH="$BUILD_CONTEXT" ;;
esac

# ── Install (rewriting the placeholder as we go) ─────────────────────────────
sed_escape() { printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'; }
SED_EXPR="s|$(sed_escape "$UNIT_PLACEHOLDER")|$(sed_escape "$UNIT_PATH")|g"

render() {  # render <mode> <src> <dest-dir>
  local mode="$1" src="$2" dest="$3/$(basename "$2")" tmp
  tmp="$(mktemp)"
  sed "$SED_EXPR" "$src" > "$tmp"
  install -m "$mode" "$tmp" "$dest"
  rm -f "$tmp"
}

mkdir -p "$QUADLET_DIR" "$UNIT_DIR" "$BIN_DIR"

echo "==> Build context      -> $BUILD_CONTEXT  (units use: $UNIT_PATH)"

echo "==> Quadlet units      -> $QUADLET_DIR"
for f in "$REPO_DIR"/deploy/quadlet/*.network \
         "$REPO_DIR"/deploy/quadlet/*.build \
         "$REPO_DIR"/deploy/quadlet/*.container; do
  render 0644 "$f" "$QUADLET_DIR"
done

echo "==> Timer + service    -> $UNIT_DIR"
render 0644 "$REPO_DIR/deploy/systemd/fbcc-update.service" "$UNIT_DIR"
render 0644 "$REPO_DIR/deploy/systemd/fbcc-update.timer"   "$UNIT_DIR"

echo "==> Update script      -> $BIN_DIR"
render 0755 "$REPO_DIR/deploy/bin/fbcc-update.sh" "$BIN_DIR"

echo "==> systemctl --user daemon-reload"
systemctl --user daemon-reload
# A previous failed build/start leaves the units in 'failed'; clear it so the
# next start isn't refused or misread as the new attempt failing.
systemctl --user reset-failed fbcc-website-build.service fbcc-website.service \
  cloudflared.service >/dev/null 2>&1 || true

# Cheap sanity check: let Podman's own generator parse what we just wrote.
if [ -x /usr/libexec/podman/quadlet ]; then
  if quadlet_out="$(/usr/libexec/podman/quadlet -user -dryrun 2>&1)"; then
    echo "==> quadlet -dryrun: units parse OK"
  else
    echo "** quadlet -dryrun reported a problem:" >&2
    printf '%s\n' "$quadlet_out" >&2
  fi
fi

cat <<EOF

Installed. Units build from: $BUILD_CONTEXT
(Move or re-clone the repo later? Just re-run this script from the new copy.)

Next steps (rootless, run as this user):

  1. Create the tunnel-token secret once (from your existing .env):
       set -a; . "$BUILD_CONTEXT/.env"; set +a
       printf '%s' "\$TUNNEL_TOKEN" | podman secret create fbcc-tunnel-token -
     Then remove the plaintext copy (Podman now holds the token):
       rm "$BUILD_CONTEXT/.env"      # or at least: chmod 600 it

  2. Let the services run without an active login session:
       loginctl enable-linger "\$USER"

  3. Build the image and start both containers:
       systemctl --user start fbcc-website.service cloudflared.service

  4. Turn on daily auto-updates for FBCC (site + tunnel):
       systemctl --user enable --now fbcc-update.timer

     Heads up: that timer updates THIS project only. The AutoUpdate=registry
     label in the units does nothing on its own — fbcc-update.timer is what
     runs 'podman auto-update'. Podman's own podman-auto-update.timer ships
     DISABLED and is not enabled here, so other containers on this host are
     not covered. To cover them:
       systemctl --user enable --now podman-auto-update.timer   # rootless
       sudo systemctl enable --now podman-auto-update.timer     # rootful
     See what is actually eligible:  podman auto-update --dry-run

  Check:  systemctl --user status fbcc-website cloudflared
  Logs:   journalctl --user -u fbcc-website -u cloudflared -f
EOF
