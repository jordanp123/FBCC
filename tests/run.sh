#!/usr/bin/env bash
# Build the site image, run it locally with the production hardening, and run
# tests/site_test.py against it: HTTP checks with Python, then page checks in
# headless Chromium. Cleans up the container, image tag and browser afterwards.
#
#   tests/run.sh                  # podman (default)
#   ENGINE=docker tests/run.sh    # docker (needs buildx for COPY --chmod)
#   tests/run.sh --http-only      # skip the browser; extra args go to site_test.py
#   tests/run.sh --click-give     # also really click Give (calls Tithe.ly's API)
#
# Environment: ENGINE (podman|docker), PORT (site, default 18080), CDP_PORT
# (Chromium DevTools, default 9333), CHROME (browser binary), OUT (screenshot
# dir, default tests/out), USERNS (podman --userns value, default
# auto:size=65536 as in the Quadlet unit; set it empty to skip).
# Needs internet access (base image, Google Fonts/embeds, Tithe.ly's give.js).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
ENGINE="${ENGINE:-podman}"
PORT="${PORT:-18080}"
CDP_PORT="${CDP_PORT:-9333}"
OUT="${OUT:-$HERE/out}"
USERNS="${USERNS-auto:size=65536}"
IMAGE="localhost/fbcc-website:test"
NAME="fbcc-site-test"
BASE="http://127.0.0.1:$PORT"

HTTP_ONLY=0
for arg in "$@"; do [ "$arg" = "--http-only" ] && HTTP_ONLY=1; done

die() { echo "!! $*" >&2; exit 1; }
command -v "$ENGINE" >/dev/null || die "$ENGINE not found (set ENGINE=podman or ENGINE=docker)"
command -v python3 >/dev/null || die "python3 not found"
command -v curl >/dev/null || die "curl not found"
if [ "$HTTP_ONLY" -eq 0 ]; then
  CHROME="${CHROME:-$(command -v chromium || command -v chromium-browser || command -v google-chrome || true)}"
  [ -n "$CHROME" ] || die "no Chromium/Chrome found (set CHROME=/path/to/browser, or pass --http-only)"
fi

CHROME_PID=""
PROFILE=""
CANARY=""
cleanup() {
  if [ -n "$CHROME_PID" ]; then
    kill "$CHROME_PID" 2>/dev/null || true
    wait "$CHROME_PID" 2>/dev/null || true
  fi
  if [ -n "$PROFILE" ]; then
    # The browser's helper processes exit a moment after the main one; give
    # them up to 5s, then force any stragglers, before deleting the profile.
    pkill -f -- "--user-data-dir=$PROFILE" 2>/dev/null || true
    for _ in $(seq 1 10); do
      pgrep -f -- "--user-data-dir=$PROFILE" >/dev/null || break
      sleep 0.5
    done
    pkill -9 -f -- "--user-data-dir=$PROFILE" 2>/dev/null || true
    rm -rf "$PROFILE"
  fi
  "$ENGINE" rm -f "$NAME" >/dev/null 2>&1 || true
  "$ENGINE" rmi "$IMAGE" >/dev/null 2>&1 || true
  [ -n "$CANARY" ] && rm -rf "$CANARY"
  return 0
}
trap cleanup EXIT

mkdir -p "$OUT"

echo "==> build image ($ENGINE)"
"$ENGINE" build -q -t "$IMAGE" "$REPO" >/dev/null

# Canary folder, mounted read-only at /canary/ in the webroot. site_test.py
# writes real files with blocked names into it (backup.zip, .env, x.php, ...),
# so the blocked-path checks prove nginx refuses to serve files that exist,
# not just that they're missing. World-readable: the nginx user (uid 7001)
# doesn't own it.
CANARY="$(mktemp -d)"
chmod 755 "$CANARY"

echo "==> run container on $BASE (uid 7001, read-only, no capabilities)"
"$ENGINE" rm -f "$NAME" >/dev/null 2>&1 || true
extra=()
[ "$ENGINE" = podman ] && [ -n "$USERNS" ] && extra+=(--userns "$USERNS")
"$ENGINE" run -d --name "$NAME" -p "127.0.0.1:$PORT:8080" \
  --user 7001:7001 --read-only --security-opt no-new-privileges --cap-drop all "${extra[@]}" \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=256M \
  --tmpfs /run:rw,noexec,nosuid,nodev,size=64M \
  --tmpfs /var/cache/nginx:rw,noexec,nosuid,nodev,size=256M \
  --memory 256M --pids-limit 512 --cpus 1 \
  -v "$CANARY:/usr/share/nginx/html/canary:ro" \
  "$IMAGE" >/dev/null

for _ in $(seq 1 30); do
  curl -fs -o /dev/null "$BASE/" && break
  sleep 0.5
done
curl -fs -o /dev/null "$BASE/" || { "$ENGINE" logs "$NAME" >&2; die "site did not come up on $BASE"; }
"$ENGINE" exec "$NAME" nginx -t 2>&1 | sed 's/^/    /'

if [ "$HTTP_ONLY" -eq 0 ]; then
  # Snap Chromium (Ubuntu) has a private /tmp and can only use profile dirs it
  # can reach, so keep the throwaway profile under ~/snap/chromium/common there.
  if [ -d "$HOME/snap/chromium/common" ]; then
    PROFILE="$(mktemp -d "$HOME/snap/chromium/common/fbcc-test-XXXXXX")"
  else
    PROFILE="$(mktemp -d)"
  fi
  echo "==> start headless browser ($CHROME)"
  "$CHROME" --headless=new --remote-debugging-port="$CDP_PORT" --user-data-dir="$PROFILE" \
    --no-first-run --no-default-browser-check about:blank >"$OUT/chromium.log" 2>&1 &
  CHROME_PID=$!
  for _ in $(seq 1 40); do
    curl -fs -o /dev/null "http://127.0.0.1:$CDP_PORT/json/version" && break
    sleep 0.5
  done
  curl -fs -o /dev/null "http://127.0.0.1:$CDP_PORT/json/version" \
    || die "browser DevTools port $CDP_PORT did not open (see $OUT/chromium.log)"
fi

echo "==> run checks"
status=0
python3 -B "$HERE/site_test.py" --base "$BASE" --cdp-port "$CDP_PORT" --out "$OUT" \
  --canary-dir "$CANARY" "$@" || status=$?
if [ "$status" -ne 0 ]; then
  echo; echo "==> container log (last 20 lines)"
  "$ENGINE" logs --tail 20 "$NAME" 2>&1 | sed 's/^/    /'
fi
exit "$status"
