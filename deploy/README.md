# Deploying with Podman Quadlets (rootless)

An alternative to `docker compose` for hosts running **Podman 5.0+** with
systemd. These [Quadlet](https://docs.podman.io/en/latest/markdown/podman-systemd.unit.5.html)
units run the site as **rootless user services**, mirroring the security posture
of `docker-compose.yaml` (read-only rootfs, `no-new-privileges`, all capabilities
dropped, non-root uid, tmpfs scratch, resource limits) and keep both the site and
the tunnel **updated automatically** on a daily timer.

> Docker Compose still works exactly as before — see the main
> [README](../README.md#deploying). This is a parallel option, not a replacement.

## What's here

| File | Installed to | Purpose |
|---|---|---|
| `quadlet/fbcc-backend.network` | `~/.config/containers/systemd/` | Internal network (no egress); website ↔ tunnel |
| `quadlet/fbcc-frontend.network` | `~/.config/containers/systemd/` | Egress network; tunnel → Cloudflare edge |
| `quadlet/fbcc-website.build` | `~/.config/containers/systemd/` | Builds `localhost/fbcc-website:latest` from this repo |
| `quadlet/fbcc-website.container` | `~/.config/containers/systemd/` | The nginx site container |
| `quadlet/cloudflared.container` | `~/.config/containers/systemd/` | The Cloudflare Tunnel container |
| `systemd/fbcc-update.service` | `~/.config/systemd/user/` | One-shot: pull + rebuild + restart + tunnel update |
| `systemd/fbcc-update.timer` | `~/.config/systemd/user/` | Runs the updater daily |
| `bin/fbcc-update.sh` | `~/.local/bin/` | The update script itself |
| `install.sh` | — | Copies the above into place, points them at your checkout, reloads systemd |

## Prerequisites

- Podman **5.0 or newer**: `podman --version`
- A clone of this repo. The standard location is **`~/FBCC`**, which is what the
  shipped units carry — but you do **not** have to use it: `install.sh` points
  the units at whatever checkout you install from (see below).
- The Cloudflare tunnel token (the same `TUNNEL_TOKEN` value the compose setup
  reads from `.env`).

## Install

```bash
# From the repo root, as the unprivileged user that will own the containers:
./deploy/install.sh
```

### Where the build context comes from

The image is built from a local checkout, so the units need its path — and
podman fails the build outright if that path isn't a real directory:

```
Error: context must be a directory: "/home/you/some-old-path"
```

`install.sh` removes that footgun. It **detects the checkout it was run from**,
shows it, and lets you confirm or type a different path; every `%h/FBCC` in the
units it installs is rewritten to your answer, and the invalid-path check runs
*before* anything is written. Non-interactive forms:

```bash
./deploy/install.sh --yes                    # accept the detected checkout
./deploy/install.sh --repo-dir ~/FBCC        # explicit path
FBCC_REPO_DIR=~/FBCC ./deploy/install.sh     # same, via the environment
```

Moved or re-cloned the repo? **Re-run `./deploy/install.sh` from the new copy** —
that's the whole fix. Nothing in `quadlet/` or `systemd/` needs hand-editing.
(The installed copies under `~/.config` hold the rewritten path; the files in
git keep the `~/FBCC` default so a hand-copied unit still works for a standard
checkout.)

Then follow the four steps it prints:

```bash
# 1. Store the tunnel token as a Podman secret (kept out of the unit files and
#    off disk in plaintext). Pull it from your existing .env:
set -a; . ~/FBCC/.env; set +a
printf '%s' "$TUNNEL_TOKEN" | podman secret create fbcc-tunnel-token -

# 2. Let the services keep running with no active login session:
loginctl enable-linger "$USER"

# 3. Build the image and start both containers (the build runs first):
systemctl --user start fbcc-website.service cloudflared.service

# 4. Turn on daily auto-updates:
systemctl --user enable --now fbcc-update.timer
```

### Validate the units first (optional but recommended)

`install.sh` already runs this for you when the generator is present, but you
can dry-run it any time to catch typos or unsupported keys for your exact
Podman build:

```bash
/usr/libexec/podman/quadlet -user -dryrun
```

It prints the `.service` files Podman will generate (or an error). A clean run
means the units parse.

### Build fails with `context must be a directory`

The installed units point at a path that no longer exists (repo moved, cloned
elsewhere, different user). Check what they're using and repoint them:

```bash
grep -H FBCC ~/.config/containers/systemd/fbcc-website.build \
             ~/.config/systemd/user/fbcc-update.service

cd /path/to/your/checkout && ./deploy/install.sh   # rewrites both, reloads systemd
systemctl --user start fbcc-website.service
```

## How it works

```
                    fbcc-frontend.network (egress)
                              │
                    ┌─────────┴──────────┐
   internet ◄──────►│ cloudflared-tunnel │
                    └─────────┬──────────┘
                              │  fbcc-backend.network (internal, no egress)
                    ┌─────────┴──────────┐
                    │  nginx-fbcc :8080  │  ← built locally from this repo
                    └────────────────────┘
```

- **No host ports are published.** nginx listens on `:8080` only on the internal
  network; the tunnel reaches it there. The internal network has no route to the
  internet, so the site can be served but can't phone out — only cloudflared,
  which also sits on the egress network, can.
- The tunnel's ingress rule (configured in the Cloudflare Zero Trust dashboard)
  should point at **`http://nginx-fbcc:8080`**. The container also answers to the
  alias **`website`**, so if your dashboard config predates this and targets
  `http://website:8080`, it keeps working unchanged.

## Automatic updates

`fbcc-update.timer` fires daily (~03:30 local, with jitter) and runs
`fbcc-update.sh`, which:

1. `git pull --ff-only` in the repo,
2. rebuilds `localhost/fbcc-website:latest` (with `Pull=newer`, so the nginx base
   image is refreshed too — picking up upstream security fixes),
3. recreates the website container from the new image,
4. runs `podman auto-update`, which pulls a newer `cloudflare/cloudflared` image
   and restarts it **only if the digest changed**, rolling back automatically if
   the new image fails to start,
5. prunes dangling images.

If a rebuild fails (e.g. a bad edit to a page), the script aborts **before** the
running container is touched — the site keeps serving the last-good image.

Run an update on demand any time:

```bash
systemctl --user start fbcc-update.service
journalctl --user -u fbcc-update.service -f
```

> After a content or CSS change lands, still purge the Cloudflare edge cache
> (**Caching → Purge Everything**, or the changed URLs) — same as the compose
> workflow. The tunnel serves fresh origin content, but Cloudflare edge-caches
> CSS and images.

## Operating

```bash
# Status / logs
systemctl --user status fbcc-website cloudflared
journalctl --user -u fbcc-website -u cloudflared -f

# Restart just the site (e.g. after editing nginx.conf and rebuilding)
systemctl --user start fbcc-update.service        # full pull+rebuild+restart
#   …or rebuild + restart by hand:
systemctl --user restart fbcc-website-build.service fbcc-website.service

# Check the nginx config inside the running container
podman exec nginx-fbcc nginx -t

# Stop everything (stays stopped despite Restart=always)
systemctl --user stop fbcc-website cloudflared

# Rotate the tunnel token
podman secret rm fbcc-tunnel-token
printf '%s' "$NEW_TOKEN" | podman secret create fbcc-tunnel-token -
systemctl --user restart cloudflared.service
```

## Notes / differences from the compose setup

- **Rootless.** Units live under `~/.config` and run as your user — no root
  daemon. `loginctl enable-linger` is what lets them run at boot without you
  being logged in. To run rootful instead, drop the files in
  `/etc/containers/systemd/` and `/etc/systemd/system/`, use `systemctl`
  (no `--user`), and create the secret as root — the units themselves are the same.
- **Secret, not `.env`.** The tunnel token is a Podman secret (`fbcc-tunnel-token`)
  injected as the `TUNNEL_TOKEN` env var, rather than read from `.env`. The `.env`
  file is still handy as the source you create the secret from.
- **`no-new-privileges` is on** here (`NoNewPrivileges=true`). The compose file
  had it commented out only because the Ubuntu **snap** Docker package couldn't
  handle it; rootless Podman has no such limitation.
- **CPU limits.** `cpus`/`cpu_shares` have no dedicated Quadlet key, so they're
  set via `PodmanArgs=` (`--cpus=1` for the site, `--cpu-shares=768` for the
  tunnel). Memory and pids use the native `Memory=` / `PidsLimit=` keys.
- **cloudflared self-update is disabled** (`--no-autoupdate`) because it can't
  write to the read-only rootfs anyway; image updates come from
  `AutoUpdate=registry` + the daily `podman auto-update` instead.
