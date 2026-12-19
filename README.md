# Fords Branch Church of Christ — fordsbranch.church

Static website for [Fords Branch Church of Christ](https://fordsbranch.church) in Pikeville, KY.
Served by nginx in Docker, published to the internet through a Cloudflare Tunnel
(no ports are exposed on the server; only the tunnel can reach the site).

## Repo layout

```
├── files/                  # The webroot — everything in here is served as-is
│   ├── *.html              # Site pages (index, services, location, bulletin, events, contact, give, 404)
│   ├── robots.txt
│   ├── sitemap.xml
│   └── assets/
│       ├── css/style.css   # Single stylesheet for the whole site
│       ├── js/site.js      # All page JavaScript (the CSP forbids inline script)
│       └── images/
├── nginx.conf              # nginx server config (caching, security headers, clean URLs, custom 404)
├── Dockerfile              # nginx-unprivileged; copies the webroot read-only (files 444, dirs 755)
├── .dockerignore           # allowlist: only files/ and nginx.conf enter the build context
├── docker-compose.yaml     # website container + cloudflared tunnel container
├── deploy/                 # Podman Quadlet units + auto-update timer (see deploy/README.md)
└── tests/                  # End-to-end checks against the real container (see Testing)
```

## Updating content

| What | How |
|---|---|
| **Bulletin** | Edit the published Google Doc — the bulletin page embeds it, no deploy needed. |
| **Events** | Add/edit events in the `fordsbranchchurchofchrist@gmail.com` Google Calendar — the events page embeds it, no deploy needed. |
| **Page text** | Edit the matching file in `files/`, then deploy (below). |
| **Stylesheet** | Edit `files/assets/css/style.css`, then **bump the version** in every page's `<link ... href="assets/css/style.css?v=2" />` (v=2 → v=3, etc.), then deploy. Without the bump, returning visitors keep the old CSS for up to a day. |
| **Images** | Add the new image under a **new filename** and update the HTML to point at it. Images are cached by browsers for 1 year, so replacing a file in-place won't show up for returning visitors. |

> **Adding a *new* file** (a page, image, or any asset): just drop it under
> `files/` and deploy — the whole `files/` tree is copied into the image, so no
> Dockerfile change is needed. Editing an existing file is the same. The
> exceptions: hidden files (names starting with `.`) and blocked file types
> (`.zip`, `.sql`, `.log`, `.yml`, `.php`, …) are never served, and a few name
> fragments are blocked at Cloudflare. See
> [Server / infrastructure notes](#server--infrastructure-notes).

The pages share a shell (edit-into-every-page): header/nav and footer are
duplicated in each HTML file. When changing them, change all 8 pages (including
`404.html`, which uses absolute `/...` paths).

**JavaScript lives only in `files/assets/js/site.js`** (nav toggle, verse of the
day, image fallbacks, Tithe.ly button). The CSP forbids inline script, so an
inline `<script>` block or `onclick=""`/`onerror=""` attribute added to a page
will silently not run. Put it in `site.js` instead, then bump the version in
every page's `<script src="assets/js/site.js?v=2">` (v=2 → v=3, etc.; it is
cached for a day).

## Deploying

Two supported ways to run the site on the server — pick one:

### Docker Compose

On the server, from this repo's directory:

```bash
git pull
docker compose up -d --build
docker compose exec website nginx -t   # sanity-check the nginx config
```

### Podman Quadlets (rootless, auto-updating)

For hosts on **Podman 5+** with systemd. Runs the same two containers as
rootless user services and keeps the site **and** the tunnel updated on a daily
timer (git pull → rebuild → restart; `podman auto-update` for cloudflared). One
-time setup:

```bash
./deploy/install.sh          # then follow the 4 steps it prints
```

> **The auto-update here is FBCC's timer, not Podman's.** The
> `AutoUpdate=registry` line in the Quadlet units is only a *label* — it marks a
> container as eligible and updates nothing until something runs
> `podman auto-update`. In this setup that something is `fbcc-update.timer`
> (step 4 of the install). Podman's own `podman-auto-update.timer` ships
> **disabled** and this repo never enables it, so **other containers on the host
> are not being updated** just because FBCC is installed. To cover them, enable
> it yourself — `systemctl --user enable --now podman-auto-update.timer` for
> rootless, `sudo systemctl enable --now podman-auto-update.timer` for rootful —
> and check what's actually eligible with `podman auto-update --dry-run`.

Full details — install, secrets, auto-update scope, operations — in
[`deploy/README.md`](deploy/README.md#automatic-updates).

---

After either deploy, in the Cloudflare dashboard: **Caching → Purge Everything**
(or at least the changed asset URLs), since Cloudflare edge-caches CSS and
images.

### Secrets

The Cloudflare tunnel token is read from `.env` on the server
(`TUNNEL_TOKEN=...`). `.env` is gitignored — **never commit it**. If it ever
leaks, rotate the token in the Cloudflare Zero Trust dashboard.

## Local preview

```bash
python3 -m http.server -d files 8000
# → http://localhost:8000
```

Good enough for checking content and styling. Clean URLs (`/services`), the
custom 404, caching, and security headers only exist through nginx — to test
those, build and run the container:

```bash
docker build -t fbcc-test . && docker run --rm -p 127.0.0.1:8080:8080 fbcc-test
```

## Testing

`tests/run.sh` builds the image, runs it on `127.0.0.1:18080` with the
production hardening (uid 7001, read-only, no capabilities), checks it end to
end, and cleans up after itself. Run it after any change to the pages,
`site.js`, `nginx.conf` or the `Dockerfile`; it exits non-zero if anything fails.

```bash
tests/run.sh                  # with Podman
ENGINE=docker tests/run.sh    # with Docker (needs the buildx plugin)
tests/run.sh --http-only      # skip the browser half
tests/run.sh --click-give     # also click Give for real (calls Tithe.ly's API)
```

- **HTTP** (no browser): every page and asset, clean URLs, the custom 404,
  blocked dotfiles and file types (tested with real files of those names,
  mounted at `/canary/`), `405` for anything but GET/HEAD, security
  headers on pages, assets and errors, the CSP (no `'unsafe-inline'`, a fresh
  nonce per request), cache lifetimes, gzip.
- **Headless Chromium**: every page loads with no CSP violations, JS errors or
  failed requests; the Google Docs/Calendar/Maps embeds load; the verse of the
  day handles quotes, ranges and the John 3:16 fallback (the verse API is faked,
  so this is deterministic); injected inline `<script>`, `on*=""` handlers and
  `javascript:` links are blocked while a script carrying the response's nonce
  (what Cloudflare injects) runs; the image fallbacks; the mobile menu; the Give
  button is wired up.

Needs `python3` (standard library only), `curl`, Chromium or Chrome, and
internet access. Screenshots of each page land in `tests/out/` (gitignored).

## Server / infrastructure notes

- The nginx container runs unprivileged (`nginxinc/nginx-unprivileged:alpine-slim`),
  read-only, with all capabilities dropped and resource limits set.
- The webroot is copied read-only: every file is mode `444` and every directory
  `755`. That split matters — a directory needs its execute/traverse bit for the
  non-root runtime user (uid `7001`) to read files inside it, so the Dockerfile
  applies `--chmod=444` to the whole tree and then restores `755` on directories.
  Leaving directories at `444` strips traversal, and every request under a
  subdirectory (e.g. `/assets`) returns `403` — an unstyled site with broken
  images, served with `Content-Type: text/html` (a `nosniff` MIME error in the
  browser console) because nginx answers with the HTML error page.
- `no-new-privileges` is enabled in `docker-compose.yaml`. Note the Ubuntu
  **snap** Docker package can't handle it — if the stack ever runs on snap
  Docker, that is the line that will refuse to start.
- TLS terminates at Cloudflare; the origin only speaks plain HTTP :8080 to the
  tunnel on a private Docker network. HSTS and some security headers are also
  set at the Cloudflare edge. Note the edge **overrides** `Referrer-Policy` to
  `same-origin` (nginx is kept in sync) and — until cleaned up in the Cloudflare
  dashboard (Rules → Transform Rules → Modify Response Header) — adds two
  deprecated headers, `Expect-CT` and `X-XSS-Protection`, that are **not** in
  `nginx.conf`.
- An **enforced** `Content-Security-Policy` is set in `nginx.conf`. It shipped
  in `Content-Security-Policy-Report-Only` first, and the footprint was mapped
  across every page (front / bulletin / give) before enforcing: the only origin
  the policy would have blocked was the Cloudflare Insights beacon, which is now
  allowlisted. The Google Docs/Calendar/Maps embeds are covered by `frame-src`.
  The Tithe.ly Give button calls Tithe.ly's API (`connect-src`) and today opens
  give.tithe.ly in a **new tab**, outside our CSP; only if that fails does it
  fall back to an in-page tithe.ly iframe (`frame-src`), inside which the
  Stripe → Plaid → hCaptcha → reCAPTCHA payment stack answers to Tithe.ly's own
  CSP, not ours. `script-src` has **no** `'unsafe-inline'`, so
  injected inline script is blocked; all page JS is in `assets/js/site.js`. It
  does carry a per-request nonce (`$request_id`) — that is for Cloudflare, which
  injects an inline bot-detection ("JavaScript Detections") script into every
  page and stamps it with the nonce it reads from our CSP header. Don't add a
  Cloudflare "Cache Everything" rule for HTML: a cached page would carry a stale
  nonce. `style-src` keeps `'unsafe-inline'` (pages use `style=""` throughout,
  and the Tithe.ly widget injects inline styles). To go back to observing (e.g. before
  adding a new embed), rename the header to `Content-Security-Policy-Report-Only`.
- `nginx.conf` also hardens requests beyond the headers/CSP above: only `GET` and
  `HEAD` are allowed (anything else returns `405`), `server_tokens off` hides the
  nginx version from responses and error pages, and requests for hidden dotfiles
  (`/.git`, `/.env`, …) are denied with a `404`. So are these file types, even
  when such a file exists under `files/`: server-side scripts (`.php`, `.asp`,
  `.aspx`, `.jsp`, `.cgi`, `.sh`, `.py`, `.pl`, `.rb`) and the backups, dumps,
  archives, configs and logs scanners look for (`.sql`, `.db`, `.sqlite`,
  `.bak`, `.old`, `.orig`, `.swp`, `.zip`, `.tar`, `.gz`, `.tgz`, `.7z`,
  `.rar`, `.yml`, `.yaml`, `.ini`, `.log`). That second list is a safety net
  for a stray `backup.zip` or `site.sql` left in `files/`, which would
  otherwise be published. Don't offer a download in one of these formats.
- **Cloudflare WAF custom rules** (Security → WAF → Custom rules, action
  **Block**) stop the same probes at the edge, with a Cloudflare `403`, before
  they reach the tunnel. nginx keeps its own checks as defense in depth. Three
  rules:

  **Probes**: paths that never exist on this site.

  ```
  (lower(http.request.uri.path) contains ".php")
  or (lower(http.request.uri.path) contains ".env")
  or (lower(http.request.uri.path) contains "wp-")
  or (lower(http.request.uri.path) contains ".git")
  or (lower(http.request.uri.path) contains ".conf")
  or (lower(http.request.uri.path) contains ".asp")
  or (lower(http.request.uri.path) contains ".jsp")
  or (lower(http.request.uri.path) contains "/cgi-bin")
  or (http.request.uri.path contains "/." and not starts_with(http.request.uri.path, "/.well-known/"))
  or (http.request.uri.path.extension in {"sql" "db" "sqlite" "bak" "old" "orig" "swp" "zip" "tar" "gz" "tgz" "7z" "rar" "yml" "yaml" "ini" "log" "sh" "py" "pl" "rb" "cgi"})
  ```

  **Methods**: the site only reads.

  ```
  not http.request.method in {"GET" "HEAD"}
  ```

  **Scanners**: no user agent at all, or a scanning tool's default one.

  ```
  (http.user_agent eq "")
  or (lower(http.user_agent) contains "sqlmap")
  or (lower(http.user_agent) contains "nikto")
  or (lower(http.user_agent) contains "nuclei")
  or (lower(http.user_agent) contains "zgrab")
  or (lower(http.user_agent) contains "masscan")
  or (lower(http.user_agent) contains "wpscan")
  ```

  - `contains` matches **anywhere** in the path. Don't give a page or asset a
    name that contains one of those strings (e.g. `app.config.js` contains
    `.conf`): it would work locally and in `tests/run.sh`, which never pass
    through Cloudflare, and then return `403` on the live site.
  - `lower()` makes the match case-insensitive; without it `/index.PHP` and
    `/WP-login` got through to the origin.
  - The `/.` line blocks every hidden file or folder at any depth, as nginx's
    `location ~ /\.` does, not just `.env` and `.git`: `.aws/credentials`,
    `.ssh/`, `.htaccess`, `.DS_Store`, …. `/.well-known/` is exempt; it is
    the standard place for files like `security.txt` and domain-verification
    files.
  - The extension line uses `http.request.uri.path.extension`: already
    lowercase, and only the text after the last dot, so it has none of the
    `contains` false hits. It mirrors nginx's list; the `contains` lines
    above cover nginx's `.php`, `.asp`, `.aspx` and `.jsp`. Change both lists
    together.
  - The scanner rule deliberately leaves out `curl`, `wget` and
    `python-requests`: blocking them would block your own `curl` checks of the
    live site, and anyone can change a user agent in one setting.
  - The method rule does **not** break Cloudflare's own POSTs to our domain:
    the Web Analytics beacon (`/cdn-cgi/rum`) and bot detection
    (`/cdn-cgi/challenge-platform/…`). Cloudflare serves genuine ones before
    custom rules run. Checked in a browser on 2026-12-13: the beacon got `204`
    and bot detection `200`, while a hand-made POST to the same `/cdn-cgi/rum`
    got the WAF's `403`. If Security → Events ever shows real visitors blocked
    on `/cdn-cgi/`, add
    `and not starts_with(http.request.uri.path, "/cdn-cgi/")` to the method
    rule.
- **Cloudflare rate limiting rule: not deployed, kept ready in case it's
  needed**, e.g. if one IP ever hammers the site or the server struggles.
  Until then Cloudflare's always-on DDoS protection still covers large floods.
  To turn it on: Security → WAF → Rate limiting rules (the Free plan allows
  one, counted per IP, with a 10-second period and a 10-second block).
  Requests matching

  ```
  not starts_with(http.request.uri.path, "/cdn-cgi/")
  ```

  over **200 per 10 seconds** from one IP → **Block** for 10 seconds. Pages
  can't be cached at the edge (the CSP nonce, above), and a random `?x=` makes
  any image miss the cache, so without a limit one looping script sends every
  request through the tunnel to the server. **Don't lower it much:** on Sunday
  everyone on the church Wi-Fi shares one IP. A first visit to the home page is
  about 5 requests (page, CSS, JS, two photos), so 30 people opening it
  together make about 150. Anyone caught is blocked for only 10 seconds.
  `/cdn-cgi/` (Cloudflare's own beacon and bot-detection requests) is left out
  so it never counts against a visitor.
- The **Cloudflare Free Managed Ruleset** (Security → WAF → Managed rules)
  should show as deployed; it is on by default.
- **Deliberately not added**, though hardening guides often suggest them:
  blocking or challenging other countries (members travel, and attackers use
  US servers anyway); blocking query strings (Facebook adds `?fbclid=` to every
  shared link); serving only an allowlist of known paths (every new page would
  need a WAF edit or return `403` on the live site, and mistyped URLs would get
  Cloudflare's `403` instead of `404.html`).
- The bulletin Google Doc is publicly readable by design — keep that in mind
  before putting personal details (e.g. prayer-request specifics) in it.
