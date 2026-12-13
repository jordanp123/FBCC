# Deploying with Podman Quadlets (rootless)

An alternative to `docker compose` for hosts running **Podman 5.0+** with
systemd. These [Quadlet](https://docs.podman.io/en/latest/markdown/podman-systemd.unit.5.html)
units run the site as **rootless user services**, mirroring the security posture
of `docker-compose.yaml` (read-only rootfs, `no-new-privileges`, all capabilities
dropped, non-root uid, tmpfs scratch, resource limits) — plus a private user
namespace per container, which compose had no equivalent for — and keep both the
site and the tunnel **updated automatically** on a daily timer.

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
| `systemd/fbcc-update.timer` | `~/.config/systemd/user/` | Runs the updater daily (this is *not* Podman's `podman-auto-update.timer`) |
| `bin/fbcc-update.sh` | `~/.local/bin/` | The update script itself |
| `install.sh` | — | Copies the above into place, points them at your checkout, reloads systemd |

## Prerequisites

- Podman **5.0 or newer**: `podman --version`
- A **subuid/subgid range of at least 131072** for the user that will own the
  containers — both units use `UserNS=auto:size=65536`. **This is more than the
  distro default of 65536, so you must widen it**; the default fits one
  container, and the second fails to start. Check yours with:

  ```bash
  grep "^$USER:" /etc/subuid /etc/subgid
  ```

  If it reads `you:100000:65536`, replace both entries with a wider range —
  editing `/etc/subuid` and `/etc/subgid` as root, keeping the start offset and
  making sure the new span collides with no other line in those files:

  ```
  you:100000:262144
  ```

  Then let Podman pick up the new range (it caches the old one):

  ```bash
  podman system migrate
  ```

  A too-small range shows up as the container failing to start with a mapping
  error. See [Notes](#notes--differences-from-the-compose-setup).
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
#    `podman inspect`). Pull it from your existing .env:
set -a; . ~/FBCC/.env; set +a
printf '%s' "$TUNNEL_TOKEN" | podman secret create fbcc-tunnel-token -
#    Note: Podman's default secret driver stores the value UNENCRYPTED under
#    ~/.local/share/containers/storage/secrets/ (owner-only perms). Once the
#    secret exists, delete .env on Podman hosts (or at least chmod 600 it) so
#    the token isn't sitting in a second plaintext copy.

# 2. Let the services keep running with no active login session:
loginctl enable-linger "$USER"

# 3. Build the image and start both containers (the build runs first):
systemctl --user start fbcc-website.service cloudflared.service

# 4. Turn on daily auto-updates FOR FBCC (site + tunnel):
systemctl --user enable --now fbcc-update.timer
```

> Step 4 covers **this project only**. It does not enable Podman's own
> `podman-auto-update.timer`, which ships disabled — other containers on this
> host keep whatever update story they already had. See
> [Automatic updates](#automatic-updates).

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

> **If you run other containers on this host, read this section.** Installing
> FBCC does **not** turn on system-wide Podman auto-updates. The
> `AutoUpdate=registry` line you'll see in `cloudflared.container` is only a
> **label** — it marks a container as *eligible* and updates nothing by itself.
> Something has to actually run `podman auto-update`, and here that something is
> **`fbcc-update.timer`**, installed by this repo. Podman's own
> `podman-auto-update.timer` ships **disabled** and this repo never enables it.

### What runs, and when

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

### What that does and doesn't cover

| What | How it gets updated | Depends on |
|---|---|---|
| The site (`localhost/fbcc-website:latest`) | `git pull` → rebuild (`Pull=newer` also refreshes the nginx base image) → recreate container | `fbcc-update.timer` being enabled |
| The tunnel (`docker.io/cloudflare/cloudflared:latest`) | `podman auto-update` — pulls, restarts on digest change, rolls back on failure | the `AutoUpdate=registry` label (already set) **and** something running `podman auto-update` |
| **Anything else on the host** | **Nothing in this repo is responsible for it** — see below | you enabling `podman-auto-update.timer` yourself |

Note the website container carries no `AutoUpdate=` key at all. It's a locally
built image, so there's no registry tag for `podman auto-update` to compare
against — rebuild-and-restart *is* its update path. `podman auto-update` alone
will never update the site.

### `podman auto-update` is not scoped to FBCC

`fbcc-update.sh` calls plain `podman auto-update` with no arguments, and that
command doesn't know or care about this project. It walks **every container in
this user's Podman that was started by a systemd unit and carries an
`io.containers.autoupdate` label**. So:

- **Swept in by accident** — another rootless Quadlet container owned by *this
  same user* with `AutoUpdate=registry` will be pulled and restarted by *our*
  03:30 run, whether or not you meant to couple it to this repo. And if FBCC is
  ever removed and the timer with it, those containers silently stop updating.
- **Not touched at all** — anything under **rootful** Podman
  (`/etc/containers/systemd/`, run as root), containers owned by a **different
  user**, containers started with a bare `podman run` (no owning systemd unit →
  ineligible for auto-update entirely, label or not), and any container without
  an `AutoUpdate=` key.

Don't treat this repo's timer as the host's update mechanism. It exists to
update FBCC.

### Covering the rest of the host

Podman ships `podman-auto-update.service` and `podman-auto-update.timer`, and
every distro leaves the timer **disabled by default** — installing Podman gives
you the machinery, not the schedule. Enable it yourself:

```bash
# Rootless — containers owned by your user (~/.config/containers/systemd/)
systemctl --user enable --now podman-auto-update.timer
loginctl enable-linger "$USER"    # so it fires with no login session (already done for FBCC)

# Rootful — units in /etc/containers/systemd/, running as root
sudo systemctl enable --now podman-auto-update.timer
```

Rootless and rootful are separate worlds: enabling one does nothing for the
other. Each container you want covered also needs the label and a systemd unit:

```ini
# in that container's .container Quadlet unit
AutoUpdate=registry    # track the image's registry tag
AutoUpdate=local       # …or: restart only when a locally built image changed
```

Enabling Podman's timer alongside `fbcc-update.timer` is harmless — both call the
same idempotent `podman auto-update`, so cloudflared just gets its digest checked
twice a day. But it is **not** a substitute: `podman-auto-update.timer` never
rebuilds or restarts the website container.

### Verify what's actually armed

```bash
# Which timers exist and when they next fire — a missing row means "not enabled"
systemctl --user list-timers 'fbcc-update*' 'podman-auto-update*'
systemctl --user is-enabled podman-auto-update.timer    # 'disabled' out of the box

# Every container auto-update would consider, and whether an update is pending.
# This is the real answer to "is my stuff actually being updated?"
podman auto-update --dry-run
sudo podman auto-update --dry-run                       # …and for rootful units
```

`--dry-run` prints a UNIT / CONTAINER / IMAGE / POLICY / UPDATED row per eligible
container. **A container that isn't in that list is not being auto-updated** —
either it has no `AutoUpdate=` label or it wasn't started by systemd.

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
  file is only needed as the source you create the secret from — delete it (or
  `chmod 600` it) afterwards.
- **`no-new-privileges` is on** here (`NoNewPrivileges=true`), as in the
  compose file. (The Ubuntu **snap** Docker package can't handle it; rootless
  Podman has no such limitation.)
- **CPU limits.** `cpus`/`cpu_shares` have no dedicated Quadlet key, so they're
  set via `PodmanArgs=` (`--cpus=1` for the site, `--cpu-shares=768` for the
  tunnel). Memory and pids use the native `Memory=` / `PidsLimit=` keys.
- **cloudflared self-update is disabled** (`--no-autoupdate`) because it can't
  write to the read-only rootfs anyway; image updates come from
  `AutoUpdate=registry` + the daily `podman auto-update` instead.
- **Private user namespaces** (`UserNS=auto:size=65536`) — no compose equivalent.
  Rootless Podman already runs everything in *one* user namespace, but by
  default it maps **container uid 0 to your host uid**, the account that owns
  the checkout, `~/.local/share/containers`, the tunnel secret and `~/.ssh`.
  `auto` gives each container its own slice of your subuid range instead, so
  the host user's UID isn't mapped into the container at all and the two
  containers land on disjoint host UIDs. Both already run as non-root inside
  (7001 / 7000), so this is a second lock rather than a fix for an open door.
  Three things to know:
  - `size=` is set explicitly because `auto`'s estimate comes from the image and
    won't anticipate `User=7001`. The range has to cover **every UID the
    container touches — `User=` *and* the UIDs baked into the image**. That
    second half is the one that bites: at `size=8192` the tunnel failed with
    `crun: chdir to /home/nonroot: Permission denied`, because cloudflared's
    distroless base owns its WORKDIR as uid 65532, outside the map, so it
    resolved to the overflow id. 65536 is the whole standard UID space, so no
    image can outgrow it — at the price of needing a widened subuid range
    ([Requirements](#prerequisites)). Widening the range is deliberately
    preferred over pinning `WorkingDir=` per image: it can't be invalidated by
    an upstream base-image change.
  - `auto` won't start while any container of this user's uses
    `UserNS=keep-id` or `UserNS=nomap` — relevant only if you add one later.
  - Without kernel support for idmapped mounts, Podman chowns a private copy
    of the image per container: slower first start, more disk. Everything here
    is tmpfs or a world-readable webroot, so nothing else is affected.

  Running **rootful** instead? Then `auto` needs a `containers:` entry in
  `/etc/subuid` and `/etc/subgid` (e.g. `containers:2147483647:2147483648`)
  rather than a per-user range.
