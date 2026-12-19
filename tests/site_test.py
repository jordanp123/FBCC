#!/usr/bin/env python3
"""HTTP and headless-browser checks for the FBCC site, run against the real
nginx container. Standard library only. Normally started by tests/run.sh,
which builds the image, runs it hardened and launches Chromium first.

  python3 tests/site_test.py --base http://127.0.0.1:18080 --cdp-port 9333 \
      --canary-dir DIR   # DIR is mounted at /canary/ in the webroot

Prints PASS/FAIL per check and exits non-zero if any check failed. Needs
internet access: Google Fonts, the Google embeds and Tithe.ly's give.js load
from their real hosts. The verse-of-the-day API is never contacted: its
answers are faked so those checks are deterministic.
"""
import argparse
import base64
import http.client
import json
import os
import re
import sys
import urllib.parse

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import CDP  # noqa: E402

PAGES = ["/", "/services", "/bulletin", "/events", "/location", "/give", "/contact"]
SECURITY_HEADERS = ["x-content-type-options", "x-frame-options", "referrer-policy",
                    "permissions-policy", "content-security-policy"]

# Must never be served even though tests/run.sh makes them exist (in the
# webroot's /canary/): dotfiles and the probe extensions nginx.conf blocks.
# ".foo.css" checks the dotfile rule wins over the CSS caching rule;
# "error.LOG" that the extension match ignores case.
BLOCKED_CANARIES = [".env", ".git/config", ".foo.css", "x.php", "x.py", "index.html.bak",
                    "backup.zip", "site.tar.gz", "db.sql", "docker-compose.yml", "error.LOG"]

failures = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def section(title):
    print(f"\n── {title} " + "─" * max(0, 60 - len(title)))


# ── HTTP ──────────────────────────────────────────────────────────────────────

def request(base, method, path, headers=None):
    u = urllib.parse.urlsplit(base)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    conn.request(method, path, headers=headers or {})
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body


def csp_directives(value):
    out = {}
    for part in value.split(";"):
        words = part.split()
        if words:
            out[words[0]] = words[1:]
    return out


def http_checks(base):
    section("HTTP: status codes")
    ok_paths = PAGES + ["/index.html", "/services.html", "/robots.txt", "/sitemap.xml",
                        "/assets/css/style.css", "/assets/js/site.js",
                        "/assets/images/sanctuary.webp", "/assets/images/pastor-family.jpg"]
    for path in ok_paths:
        status = request(base, "GET", path)[0]
        check(f"GET {path} -> 200", status == 200, status)
    status = request(base, "HEAD", "/")[0]
    check("HEAD / -> 200", status == 200, status)

    status, _, body = request(base, "GET", "/does-not-exist")
    check("unknown page -> 404 with the custom 404 page",
          status == 404 and b"Page Not Found" in body, status)
    status = request(base, "GET", "/404.html")[0]
    check("GET /404.html -> 404 (internal only)", status == 404, status)
    status = request(base, "GET", "/assets/")[0]
    check("no directory listing (/assets/ -> 403)", status == 403, status)
    for method in ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"]:
        status = request(base, method, "/")[0]
        check(f"{method} / -> 405", status == 405, status)

    section("HTTP: headers")
    for path in ["/", "/assets/css/style.css", "/assets/images/sanctuary.webp", "/does-not-exist"]:
        _, headers, _ = request(base, "GET", path)
        missing = [h for h in SECURITY_HEADERS if h not in headers]
        check(f"security headers present on {path}", not missing, f"missing {missing}")
        check(f"Server header hides the nginx version on {path}",
              headers.get("server") == "nginx", headers.get("server"))

    csp = csp_directives(request(base, "GET", "/")[1]["content-security-policy"])
    script_src = csp.get("script-src", [])
    check("script-src has no 'unsafe-inline'", "'unsafe-inline'" not in script_src, script_src)
    nonces = [w for w in script_src if w.startswith("'nonce-")]
    check("script-src carries one 128-bit nonce",
          len(nonces) == 1 and re.fullmatch(r"'nonce-[0-9a-f]{32}'", nonces[0]), nonces)
    check("frame-ancestors 'self' and object-src 'none'",
          csp.get("frame-ancestors") == ["'self'"] and csp.get("object-src") == ["'none'"])
    seen = {re.search(r"'nonce-([0-9a-f]+)'", request(base, "GET", "/")[1]["content-security-policy"]).group(1)
            for _ in range(5)}
    check("nonce is different on every request", len(seen) == 5, f"{len(seen)} distinct of 5")

    section("HTTP: caching and compression")
    cc = lambda p: request(base, "GET", p)[1].get("cache-control", "")  # noqa: E731
    check("CSS/JS cached for a day", cc("/assets/css/style.css") == "max-age=86400"
          and cc("/assets/js/site.js") == "max-age=86400")
    check("images cached for a year", cc("/assets/images/sanctuary.webp") == "max-age=31536000")
    check("HTML not given a cache lifetime (nonce must stay fresh)", cc("/") == "", cc("/"))
    enc = request(base, "GET", "/assets/css/style.css", {"Accept-Encoding": "gzip"})[1].get("content-encoding")
    check("CSS is gzipped", enc == "gzip", enc)


def canary_checks(base, canary_dir):
    section("HTTP: blocked files that do exist")
    for name in ["ok.txt"] + BLOCKED_CANARIES:
        path = os.path.join(canary_dir, name)
        parent = os.path.dirname(path)
        if parent != canary_dir.rstrip("/"):
            os.makedirs(parent, exist_ok=True)
            os.chmod(parent, 0o755)
        with open(path, "w") as f:
            f.write("canary\n")
        os.chmod(path, 0o644)  # the nginx user doesn't own it
    status = request(base, "GET", "/canary/ok.txt")[0]
    check("control: an ordinary file in /canary/ is served", status == 200, status)
    for name in BLOCKED_CANARIES:
        status, _, body = request(base, "GET", "/canary/" + name)
        check(f"GET /canary/{name} -> 404 (blocked)", status == 404 and b"canary" not in body, status)


# ── Browser ───────────────────────────────────────────────────────────────────

# Injected through CDP, so it runs even under the CSP: records every violation.
CSP_HOOK = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', e => window.__csp.push(
  e.effectiveDirective + ' blocked ' + (e.blockedURI || 'inline') + ' at ' + e.sourceFile + ':' + e.lineNumber));
"""

JOHN_3_16 = ("“For God so loved the world that he gave his one and only Son, that whoever believes "
             "in him shall not perish but have eternal life.”")

# Fake verse-of-the-day API responses: [description, response, expected text, ref, href suffix].
# None as the response makes the request fail (network error).
VERSE_CASES = [
    ("plain verse is wrapped in quotes",
     [{"bookname": "Genesis", "chapter": "1", "verse": "1",
       "text": "In the beginning God created the heavens and the earth."}],
     "“In the beginning God created the heavens and the earth.”", "Genesis 1:1",
     "search=Genesis%201%3A1"),
    ("verse opening with its own quote gets one opening quote, not two",
     [{"bookname": "Matthew", "chapter": "5", "verse": "21",
       "text": "“You have heard that it was said to an older generation, ‘Do not murder.’ "},
      {"bookname": "Matthew", "chapter": "5", "verse": "22",
       "text": "But I say to you that anyone who is angry with a brother will be subjected to judgment."}],
     "“You have heard that it was said to an older generation, ‘Do not murder.’ But I say to you that "
     "anyone who is angry with a brother will be subjected to judgment.”", "Matthew 5:21-22",
     "search=Matthew%205%3A21-22"),
    ("verse entirely in quotes is not double-quoted at either end",
     [{"bookname": "Testament", "chapter": "3", "verse": "4", "text": "“A fully quoted verse.”"}],
     "“A fully quoted verse.”", "Testament 3:4", "search=Testament%203%3A4"),
    ("passage across chapters gets a chapter:verse range",
     [{"bookname": "Genesis", "chapter": "1", "verse": "31", "text": "And it was very good."},
      {"bookname": "Genesis", "chapter": "2", "verse": "1", "text": "The heavens and the earth were completed."}],
     "“And it was very good. The heavens and the earth were completed.”", "Genesis 1:31-2:1",
     "search=Genesis%201%3A31-2%3A1"),
    ("API failure falls back to John 3:16", None, JOHN_3_16, "John 3:16", "search=John+3:16"),
    ("empty API answer falls back to John 3:16", [],
     JOHN_3_16, "John 3:16", "search=John+3:16"),
]


class Browser:
    def __init__(self, base, port, out):
        self.base, self.out = base, out
        self.c = CDP(port)
        # Fake verse-of-the-day API answer (None = network error). Faked for the
        # whole run so an outage at labs.bible.org can't fail the page checks;
        # CSP still applies, since connect-src is enforced before the request.
        self.verse = VERSE_CASES[0][1]
        self.inject = None      # HTML to splice into the next "/" document response
        self.c.handlers.append(self._on_event)
        for domain in ("Page", "Runtime", "Log", "Network"):
            self.c.call(f"{domain}.enable")
        self.c.call("Target.setDiscoverTargets", discover=True)  # to see Give's new tab
        self.c.call("Network.setCacheDisabled", cacheDisabled=True)
        self.c.call("Page.addScriptToEvaluateOnNewDocument", source=CSP_HOOK)
        self.c.call("Fetch.enable", patterns=[
            {"urlPattern": "https://labs.bible.org/*", "requestStage": "Request"},
            {"urlPattern": base + "/", "resourceType": "Document", "requestStage": "Response"}])
        self.viewport(1280, 900)

    def _on_event(self, m):
        if m.get("method") != "Fetch.requestPaused":
            return
        p, c = m["params"], self.c
        rid, url = p["requestId"], p["request"]["url"]
        if url.startswith("https://labs.bible.org/"):
            if self.verse is None:
                c.send("Fetch.failRequest", requestId=rid, errorReason="Failed")
            else:
                c.send("Fetch.fulfillRequest", requestId=rid, responseCode=200,
                       responseHeaders=[{"name": "Content-Type", "value": "application/json"},
                                        {"name": "Access-Control-Allow-Origin", "value": "*"}],
                       body=base64.b64encode(json.dumps(self.verse).encode()).decode())
        elif "responseStatusCode" in p and self.inject:
            body = c.call("Fetch.getResponseBody", requestId=rid)
            html = base64.b64decode(body["body"]).decode() if body["base64Encoded"] else body["body"]
            nonce = re.search(r"'nonce-([^']+)'", next(
                h["value"] for h in p["responseHeaders"] if h["name"].lower() == "content-security-policy"))
            html = html.replace("</body>", self.inject.replace("{NONCE}", nonce.group(1)) + "</body>", 1)
            c.send("Fetch.fulfillRequest", requestId=rid, responseCode=p["responseStatusCode"],
                   responseHeaders=[h for h in p["responseHeaders"]
                                    if h["name"].lower() not in ("content-length", "content-encoding")],
                   body=base64.b64encode(html.encode()).decode())
        else:
            c.send("Fetch.continueRequest", requestId=rid)

    def viewport(self, width, height, mobile=False):
        self.c.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                    deviceScaleFactor=1, mobile=mobile)

    def open(self, path, settle=2.0):
        """Navigate, wait for load + settle time; return the index of the first new event."""
        start = len(self.c.events)
        self.c.call("Page.navigate", url=self.base + path)
        self.c.wait_for(lambda: any(e.get("method") == "Page.loadEventFired"
                                    for e in self.c.events[start:]), 30)
        self.c.pump(settle)
        return start

    def screenshot(self, name):
        data = self.c.call("Page.captureScreenshot", format="png")["data"]
        with open(os.path.join(self.out, name + ".png"), "wb") as f:
            f.write(base64.b64decode(data))

    def problems(self, start):
        """JS errors, console errors and failed loads seen since event index `start`."""
        urls, out = {}, []
        for e in self.c.events[start:]:
            m, p = e.get("method"), e.get("params", {})
            if m == "Runtime.exceptionThrown":
                d = p["exceptionDetails"]
                out.append("exception: " + (d.get("exception", {}).get("description") or d.get("text", ""))[:200])
            elif m == "Runtime.consoleAPICalled" and p["type"] in ("error", "assert"):
                out.append("console.error: " + " ".join(str(a.get("value", a.get("description", "")))
                                                        for a in p["args"])[:200])
            elif m == "Network.requestWillBeSent":
                urls[p["requestId"]] = p["request"]["url"]
            elif m == "Network.loadingFailed" and not p.get("canceled"):
                out.append(f"failed: {urls.get(p['requestId'], '?')[:100]} "
                           f"({p.get('blockedReason') or p.get('errorText')})")
            elif m == "Network.responseReceived" and p["response"]["status"] >= 400 and p["type"] != "Document":
                out.append(f"HTTP {p['response']['status']}: {p['response']['url'][:100]}")
        return out

    def documents_loaded(self, start):
        """URLs of documents (incl. cross-origin iframes) that came back 200 since `start`."""
        return [e["params"]["response"]["url"] for e in self.c.events[start:]
                if e.get("method") == "Network.responseReceived" and e["params"]["type"] == "Document"
                and e["params"]["response"]["status"] == 200]


def browser_checks(base, cdp_port, out, click_give):
    b = Browser(base, cdp_port, out)
    c = b.c

    section("Browser: every page, desktop")
    for path in PAGES + ["/does-not-exist"]:
        start = b.open(path)
        violations = c.eval("window.__csp")
        check(f"{path}: no CSP violations", not violations, violations)
        problems = b.problems(start)
        check(f"{path}: no JS errors or failed loads", not problems, problems)
        check(f"{path}: style.css applied and site.js included",
              c.eval("!!document.querySelector('script[src*=\"site.js\"]') && "
                     "[...document.styleSheets].some(s => (s.href || '').includes('style.css'))"))
        b.screenshot("desktop_" + (path.strip("/") or "index"))

    section("Browser: embeds (scrolled into view; they are loading=lazy)")
    expected = {"/bulletin": ["https://docs.google.com/document/"],
                "/events": ["https://calendar.google.com/calendar/embed"],
                "/location": ["https://www.google.com/maps/embed", "https://www.google.com/maps/embed"]}
    for path, prefixes in expected.items():
        start = b.open(path, settle=0.5)
        count = c.eval("document.querySelectorAll('iframe').length")
        for i in range(count):
            c.eval(f"document.querySelectorAll('iframe')[{i}].scrollIntoView({{block: 'center'}})")
            c.pump(0.5)

        def loaded():
            docs = b.documents_loaded(start)
            return all(sum(d.startswith(p) for d in docs) >= prefixes.count(p) for p in prefixes)
        ok = c.wait_for(loaded, 15)
        check(f"{path}: {len(prefixes)} embed(s) loaded and not blocked by CSP", ok,
              [d[:80] for d in b.documents_loaded(start)])
        blocked = [p for p in b.problems(start) if "csp" in p.lower()]
        check(f"{path}: no embed blocked by CSP", not blocked, blocked)
        b.screenshot("embeds_" + path.strip("/"))

    section("Browser: verse of the day (API responses faked)")
    for name, response, text, ref, href_end in VERSE_CASES:
        b.verse = response
        b.open("/", settle=0.2)
        # votd-ref starts empty (votd-text says "Loading…"); it fills when site.js is done.
        got = c.wait_for(lambda: c.eval(
            "(r => r.textContent ? {text: document.getElementById('votd-text').textContent,"
            " ref: r.textContent, href: r.href} : null)(document.getElementById('votd-ref'))"), 10)
        ok = bool(got) and got["text"] == text and got["ref"] == ref and got["href"].endswith(href_end)
        check(f"verse: {name}", ok, got)
    b.verse = VERSE_CASES[0][1]

    section("Browser: CSP blocks injected script, allows Cloudflare's nonce")
    b.inject = ('<script nonce="{NONCE}">window.__nonce_ok = 1;</script>'
                '<script nonce="0123456789abcdef0123456789abcdef">window.__bad_nonce = 1;</script>'
                '<script>window.__inline = 1;</script>'
                '<img src="/nope.png" onerror="window.__onerror = 1">'
                '<a id="jsurl-link" href="javascript:window.__jsurl = 1">x</a>')
    b.open("/")
    c.eval("document.getElementById('jsurl-link').click()")
    c.pump(0.5)
    b.inject = None
    check("inline script with the response's nonce runs (Cloudflare's injection)", c.eval("window.__nonce_ok === 1"))
    check("inline script with a wrong nonce is blocked", c.eval("window.__bad_nonce === undefined"))
    check("plain inline <script> is blocked", c.eval("window.__inline === undefined"))
    check("on*= event-handler attribute is blocked", c.eval("window.__onerror === undefined"))
    check("javascript: URL is blocked", c.eval("window.__jsurl === undefined"))
    check("site.js still runs alongside (verse filled in)",
          c.wait_for(lambda: c.eval("document.getElementById('votd-ref').textContent.length > 0"), 10))

    section("Browser: image fallbacks")
    c.call("Network.setBlockedURLs", urls=["*sanctuary.webp*", "*pastor-family.jpg*"])
    b.open("/")
    c.call("Network.setBlockedURLs", urls=[])
    state = c.eval("({hero: document.getElementById('hero').classList.contains('hero-fallback'),"
                   " heroImg: document.querySelector('#hero img').style.display,"
                   " pastor: document.querySelector('.pastor-card img').style.display})")
    check("hero falls back when its image fails", state["hero"] and state["heroImg"] == "none", state)
    check("pastor photo hides when it fails", state["pastor"] == "none", state)
    b.screenshot("images_blocked")
    b.open("/")
    check("images load normally otherwise", c.eval(
        "[...document.querySelectorAll('#hero img, .pastor-card img')].every(i => i.complete && i.naturalWidth > 0)"
        " && !document.getElementById('hero').classList.contains('hero-fallback')"))

    section("Browser: mobile navigation")
    b.viewport(390, 844, mobile=True)
    b.open("/services")
    nav = c.eval("""(() => {
      const t = document.getElementById('navToggle'), n = document.getElementById('siteNav');
      const shown = getComputedStyle(t).display !== 'none';
      const before = n.classList.contains('open');
      t.click(); const opened = n.classList.contains('open') && t.getAttribute('aria-expanded') === 'true';
      t.click(); const closed = !n.classList.contains('open') && t.getAttribute('aria-expanded') === 'false';
      t.click();
      return {shown, before, opened, closed};
    })()""")
    check("menu button shown on a phone-width screen", nav["shown"], nav)
    check("menu opens and closes, aria-expanded follows", not nav["before"] and nav["opened"] and nav["closed"], nav)
    b.screenshot("mobile_nav_open")
    b.viewport(1280, 900)

    section("Browser: Tithe.ly Give button")
    b.open("/give")
    wired = c.eval("({lib: typeof window.create_tithely_widget,"
                   " handler: typeof document.querySelector('.tithely-give-btn').onclick})")
    check("give.js loaded from tithe.ly", wired["lib"] == "function", wired)
    check("site.js wired the Give button", wired["handler"] == "function", wired)
    if click_give:
        box = c.eval("(r => ({x: r.x + r.width / 2, y: r.y + r.height / 2}))"
                     "(document.querySelector('.tithely-give-btn').getBoundingClientRect())")
        click_at = len(c.events)
        for kind in ("mousePressed", "mouseReleased"):  # a real click, so window.open is allowed
            c.call("Input.dispatchMouseEvent", type=kind, x=box["x"], y=box["y"], button="left", clickCount=1)

        def opened():
            for e in c.events[click_at:]:
                info = e.get("params", {}).get("targetInfo", {})
                if e.get("method") == "Target.targetInfoChanged" and "tithe.ly" in info.get("url", ""):
                    return info
            return c.eval("!!document.getElementById('tithely-widget-wrapper')") and {"targetId": None}
        result = c.wait_for(opened, 15)
        check("clicking Give opens Tithe.ly (new tab or overlay)", bool(result), result)
        check("no CSP violations after clicking Give", not c.eval("window.__csp"), c.eval("window.__csp"))
        if result and result.get("targetId"):
            c.call("Target.closeTarget", targetId=result["targetId"])
    else:
        print("skip  clicking Give (pass --click-give; it calls Tithe.ly's real API)")



def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:18080", help="site URL (default %(default)s)")
    ap.add_argument("--cdp-port", type=int, default=9333, help="Chromium remote-debugging port")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "out"),
                    help="where screenshots go (default %(default)s)")
    ap.add_argument("--http-only", action="store_true", help="skip the browser checks")
    ap.add_argument("--click-give", action="store_true",
                    help="really click Give (contacts Tithe.ly's API, which logs the visit)")
    ap.add_argument("--canary-dir",
                    help="host folder mounted at /canary/ in the webroot (tests/run.sh sets it up)")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    os.makedirs(args.out, exist_ok=True)

    http_checks(base)
    if args.canary_dir:
        canary_checks(base, args.canary_dir)
    else:
        print("\nSKIP  blocked-file checks (no --canary-dir; tests/run.sh passes one)")
    if not args.http_only:
        browser_checks(base, args.cdp_port, args.out, args.click_give)

    print(f"\n{len(failures)} check(s) failed" if failures else "\nAll checks passed")
    if not args.http_only:
        print(f"Screenshots: {args.out}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
