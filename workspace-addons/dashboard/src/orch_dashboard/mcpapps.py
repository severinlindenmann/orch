"""MCP Apps in Chat (ORCH-4614, step ORCH-4671): how the dashboard shows the small app of a connected MCP server.

The core keeps each app as one file named by its own hash (orch.mcpapps); this module answers it as a page, only ever
inside the Chat page's locked frame:

- the frame is `sandbox="allow-scripts"` and the answer carries the same `sandbox allow-scripts` in its
  Content-Security-Policy, so the app runs with an opaque origin: no dashboard cookie, no storage, no reach into the
  dashboard page, its page secret or /api (a request from it is cross-site and refused);
- the policy is built here from the server's declared domains, never taken from the app: nothing outside unless the
  server declared it, and only plain https host names pass (`domains`);
- the app cannot take its frame elsewhere either: the dashboard page's own policy lets a frame load only this server.

- the page policy does not cover every request: a `<link rel="prerender">` fetches any address, with what the app knows
  in it (ORCH-4754). So the answer carries a second list, `Connection-Allowlist` (`allowlist`), which the browser holds
  against every connection of the page, before it is made: the declared domains, no redirects, nothing else. Chromium
  has it since version 152 (tried: 151 lets the link out, 152 does not, also over plain http from another computer);
  an older one gets no app page (`frame_request_ok`, by the version it says it is). Firefox and Safari do not know the
  list; they were not tried.
- no page policy covers peer connections (WebRTC), which reach any address: `OPENING` runs before the app and takes them
  away, and removes every frame the app makes before it loads, since a new frame would have them again.

The browser test (clickthrough f-chat-mcp-app-sandbox) tries every way out in Chromium, and the prerender link in full
Chromium with a control run without the list (the headless shell never prerenders); no other browser was tried.
Known limits: an app can make the browser look up a host name or open a bare connection to it (preconnect), without a
request; and a declared name is checked as text only, so one that points to an address of this network passes. The
person sees the names before saying yes (ORCH-4673).

The same lock holds the own page or own piece of an add-on made in a workspace (ORCH-4744, `own_page`): its file from
the copy the person said yes to, with nothing declared, so nothing outside at all.

Design note and outside challenge: ORCH-4669 (mcp-apps-design-2026-12-21.md, section 8 wins). Two points differ: the
bridge stays on window messages, because apps built with the spec's own library know no other way; and the address has
no key, because the page needs the sign-in, is asked for only by a frame of this app, and stays locked in anywhere.
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_DOMAINS = 16  # per list
# One label: letters, digits and inner dashes; punycode (xn--) is refused so a look-alike name cannot pass as ASCII.
_LABEL = r"(?!xn--)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"(?:\*\.)?{_LABEL}(?:\.{_LABEL})+")
# 10.0.0.1 and other endings that are a number: an address, not a name. A browser reads 0x7f.0x1 as 127.0.0.1.
_TLD_NUM = re.compile(r".*\.(?:[0-9]+|0x[0-9a-f]*)")
_LOCAL_END = (".localhost", ".local", ".internal", ".home.arpa", ".lan")

NOT_FOUND = (404, b"not found", "text/plain; charset=utf-8", {})
# Headers of every app page answer (challenge point 1; _send adds nosniff): no address leaks to the outside, no copy
# kept, no other site may load it, and every powerful browser feature is off.
HEADERS = {
    "Referrer-Policy": "no-referrer",
    "X-DNS-Prefetch-Control": "off",
    "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": (
        "camera=(), microphone=(), geolocation=(), clipboard-read=(), clipboard-write=(), usb=(), serial=(), "
        "hid=(), bluetooth=(), payment=(), display-capture=(), fullscreen=(), publickey-credentials-get=()"
    ),
}

# The first thing in every app page, before a line of the app: no peer connections, and no frame inside, wherever it
# is put (a microtask after it was added, so before it loads; the policy's frame-src does not cover srcdoc and
# javascript: frames). It uses only what it took before the app ran, so an app that changes the built-ins changes
# nothing here (options without a prototype, for the same reason). A shadow tree is looked after from a step queued before the tree exists (an app that runs out of
# stack in between cannot skip it) and is never clonable: a copy would be a tree nobody looks after. The calls that
# read markup into such trees go too; `page` takes the attribute for them out of the app's own markup.
OPENING = """<!doctype html><script>(() => {
  const run = Reflect.apply, one = Document.prototype.querySelector, oneIn = DocumentFragment.prototype.querySelector;
  const away = Element.prototype.remove, attach = Element.prototype.attachShadow, later = queueMicrotask;
  const Seen = MutationObserver, see = Seen.prototype.observe, inside = 'iframe,frame,object,embed,fencedframe';
  const watch = (root, find) => {
    const clear = () => { let e; while ((e = run(find, root, [inside]))) run(away, e, []); };
    run(see, new Seen(clear), [root, {__proto__: null, childList: true, subtree: true}]);
    clear();
  };
  watch(document, one);
  Element.prototype.attachShadow = function (how) {
    let root = null;
    const as = {__proto__: null, mode: how.mode, delegatesFocus: !!how.delegatesFocus, slotAssignment: how.slotAssignment || 'named', clonable: false, serializable: false};
    run(later, window, [() => { if (root) watch(root, oneIn); }]);
    return (root = run(attach, this, [as]));
  };
  for (const k of ['RTCPeerConnection', 'webkitRTCPeerConnection']) delete window[k];
  for (const k of ['write', 'writeln']) delete Document.prototype[k];
  for (const o of [Element.prototype, ShadowRoot.prototype, Document])
    for (const k of Object.getOwnPropertyNames(o)) if (/HTML/.test(k) && !/^(inner|outer|get|insertAdjacent)HTML$/.test(k)) delete o[k];
})();</script>"""
ALLOWLIST_SINCE = 152  # the first Chromium that holds a page to its Connection-Allowlist
_CHROMIUM = re.compile(r"Chrom(?:e|ium)/([0-9]{1,6})")  # Edge, Opera and the headless one say it too
_SHADOW = re.compile("shadowrootmode", re.IGNORECASE)


def domain(entry) -> str | None:
    """One declared domain as `https://host` (or `https://*.host`), or None when it is not a plain https host name.

    Taken: `https://maps.example.org`, `https://*.example.org`, `maps.example.org` (https is added). Refused: other
    schemes, ports, paths, queries, user@host, quotes, spaces, commas, semicolons, IP addresses, localhost and local
    names, punycode, `*` alone and `*.tld`."""
    if not isinstance(entry, str) or len(entry) > 253 + 10:
        return None
    s = entry.strip().lower()
    if s.startswith("https://"):
        s = s[len("https://") :]
    elif "://" in s:
        return None
    s = s.rstrip("/")
    if not _HOST.fullmatch(s) or _TLD_NUM.fullmatch(s):
        return None
    bare = s.removeprefix("*.")
    if bare == "localhost" or bare.endswith(_LOCAL_END):
        return None
    return "https://" + s


def domains(values) -> tuple[list[str], list]:
    """(the declared domains orch takes, the entries it dropped). At most MAX_DOMAINS are taken, no doubles."""
    taken: list[str] = []
    dropped: list = []
    for v in values if isinstance(values, list) else ([] if values is None else [values]):
        d = domain(v)
        if d is None or len(taken) >= MAX_DOMAINS:
            dropped.append(v)
        elif d not in taken:
            taken.append(d)
    return taken, dropped


def policy(ui: dict | None) -> str:
    """The Content-Security-Policy of one app page from the server's `_meta.ui` (spec 2026-01-26).

    resourceDomains open scripts, styles, pictures, fonts and media from there; connectDomains open fetch and web
    sockets to there; frameDomains and baseUriDomains are not taken in phase 1 (no frames inside, no <base>)."""
    csp = (ui or {}).get("csp") if isinstance(ui, dict) else None
    csp = csp if isinstance(csp, dict) else {}
    res, _ = domains(csp.get("resourceDomains"))
    con, _ = domains(csp.get("connectDomains"))
    r = "".join(" " + d for d in res)
    connect = " ".join(con + [d.replace("https://", "wss://", 1) for d in con]) or "'none'"
    return (
        "sandbox allow-scripts; default-src 'none'; "
        f"script-src 'unsafe-inline'{r}; style-src 'unsafe-inline'{r}; img-src data:{r}; font-src data:{r}; "
        f"media-src data:{r}; connect-src {connect}; frame-src 'none'; child-src 'none'; worker-src 'none'; "
        "manifest-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    )


def allowlist(ui: dict | None) -> str:
    """The Connection-Allowlist of one app page: the same declared domains as `policy`, `()` = no connection at all."""
    csp = (ui or {}).get("csp") if isinstance(ui, dict) else None
    csp = csp if isinstance(csp, dict) else {}
    named = [d for k in ("resourceDomains", "connectDomains") for d in domains(csp.get(k))[0]]
    both = [u for d in dict.fromkeys(named) for u in (d, d.replace("https://", "wss://", 1))]
    return "(" + " ".join(f'"{u}"' for u in both) + ")"


def page(root: Path, app: str) -> tuple[int, bytes, str, dict, str | None]:
    """(code, body, content type, headers, policy) of one kept app."""
    from orch import mcpapps

    doc = mcpapps.load(root, app)
    if doc is None:
        return (*NOT_FOUND, None)
    return _locked("", doc["html"], doc["ui"])


def _locked(before: str, html: str, ui: dict | None) -> tuple[int, bytes, str, dict, str | None]:
    """One page in the lock: OPENING first, then orch's own `before`, then the page with its shadow trees taken out."""
    return (
        200,
        (OPENING + before + _SHADOW.sub("data-no-shadow", html)).encode(),
        "text/html; charset=utf-8",
        {**HEADERS, "Connection-Allowlist": allowlist(ui)},
        policy(ui),
    )


# What an own page finds ready (ORCH-4744): orch's colours as `--orch-*`, `orch.show(fn)` (called with the add-on's
# data, now and each time it changes) and `orch.act(verb, target)` (asks for one of the add-on's own buttons). It says
# after every draw that it drew, or that it failed, so the dashboard can show the normal blocks instead.
BRIDGE = """<meta name="color-scheme" content="dark"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>*{box-sizing:border-box}body{margin:0;font:14px/20px system-ui,sans-serif;color:var(--orch-text);background:transparent;overflow-wrap:anywhere}</style>
<script>(() => {
  const up = parent, post = up.postMessage.bind(up), say = m => post(m, '*');
  let draw = null, last = null, drawn = false, high = 0;
  const size = () => {
    const px = Math.ceil(document.documentElement.getBoundingClientRect().height);
    if (px !== high) { high = px; say({orch: 'height', px}); }
  };
  const failed = e => say({orch: 'error', text: String(e && e.message || e).slice(0, 200)});
  const run = () => {
    if (!draw || !last) return;
    try { draw(last.data, {name: last.name, at: last.at}); } catch (e) { failed(e); return; }
    drawn = true; say({orch: 'shown', n: last.n}); size();
  };
  addEventListener('message', e => {
    if (e.source !== up || !e.data || e.data.orch !== 'data') return;
    last = e.data;
    for (const [k, v] of Object.entries(last.colours || {})) document.documentElement.style.setProperty('--orch-' + k, v);
    run();
  });
  addEventListener('error', e => { if (!drawn) failed(e.message); });
  addEventListener('DOMContentLoaded', () => { new ResizeObserver(size).observe(document.documentElement); say({orch: 'ready'}); });
  window.orch = Object.freeze({
    show(fn) { draw = fn; run(); },
    act(verb, target) { say({orch: 'act', verb: String(verb), target: String(target)}); },
  });
})();</script>
"""


def own_page(root: Path, name: str, file: str) -> tuple[int, bytes, str, dict, str | None]:
    """(code, body, content type, headers, policy) of an own page or piece of the add-on `name`: only from the copy
    the person said yes to, only while the add-on is on here."""
    from orch import addonown

    html = addonown.page_html(root, name, file)
    return (*NOT_FOUND, None) if html is None else _locked(BRIDGE, html, None)


def frame_request_ok(headers) -> bool:
    """Only a frame of this dashboard (Chat's, an own page's) loads an app page: an iframe, from this app. A tab, a link, a script or a
    sandboxed page (cross-site) gets nothing. A browser sends no Sec-Fetch headers to a plain-http address of another
    computer: then the page still runs only sandboxed (its policy says so), opened in a tab too. A Chromium too old
    for the Connection-Allowlist gets nothing: a prerender link would get out of it."""
    old = _CHROMIUM.search(headers.get("user-agent") or "")  # names ignore case
    if old and int(old[1]) < ALLOWLIST_SINCE:
        return False
    dest, site = headers.get("Sec-Fetch-Dest"), headers.get("Sec-Fetch-Site")
    if dest is None and site is None:
        return True
    return dest == "iframe" and site == "same-origin"
