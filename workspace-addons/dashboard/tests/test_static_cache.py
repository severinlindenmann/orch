"""ORCH-1664: every page load sent the page's own files again (about 2.6 MB, no-store, not compressed: 15 s on a slow
link). Now they are kept by the browser and checked by content hash (ETag + no-cache, 304 when unchanged), and text
goes gzip-compressed when the browser accepts it. The page itself and every /api/ answer are still never kept."""

import gzip
import http.client
import itertools

import pytest

from orch_dashboard import server as srv_mod
from orch_dashboard.server import STATIC_CACHE, kit_file, web_file

STATIC = [
    ("/kit/widgets.css", lambda: kit_file("widgets.css")[0]),
    ("/kit/xterm.js", lambda: kit_file("xterm.js")[0]),
    ("/pages/ticket.js", lambda: web_file("pages/ticket.js")),
    ("/app.js", lambda: web_file("app.js")),
    ("/style.css", lambda: web_file("style.css")),
    ("/kit/icons.js", lambda: kit_file("icons.js")[0]),
]


def _get(base, path, headers=None):
    port = int(base.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
    r = c.getresponse()
    out = r.status, r.read(), {k.lower(): v for k, v in r.getheaders()}, r.getheaders()
    c.close()
    return out


@pytest.mark.parametrize("path,raw", STATIC)
def test_a_static_file_is_gzipped_when_accepted_and_plain_otherwise(server, path, raw):
    code, body, h, _ = _get(server, path, {"Accept-Encoding": "gzip, deflate, br"})
    assert code == 200 and h["content-encoding"] == "gzip" and "Accept-Encoding" in h["vary"]
    assert gzip.decompress(body) == raw() and len(body) < len(raw()) / 2
    assert h["content-length"] == str(len(body))
    for plain in ({}, {"Accept-Encoding": "identity"}, {"Accept-Encoding": "gzip;q=0, deflate"}):
        code, body, h, _ = _get(server, path, plain)
        assert code == 200 and "content-encoding" not in h and body == raw(), plain
        assert "Accept-Encoding" in h["vary"]


@pytest.mark.parametrize("path,raw", STATIC)
def test_a_static_file_is_kept_and_answers_304_while_unchanged(server, path, raw):
    for enc in ({"Accept-Encoding": "gzip"}, {}):
        code, _, h, _ = _get(server, path, enc)
        assert code == 200 and h["cache-control"] == STATIC_CACHE == "private, no-cache"
        tag = h["etag"]
        assert tag.startswith('"') and tag.endswith('"')
        code, body, h2, _ = _get(server, path, {**enc, "If-None-Match": tag})
        assert code == 304 and body == b"" and h2["etag"] == tag
        # a 304 carries the same rules as the file: kept, never sniffed, the same security policy
        assert h2["cache-control"] == STATIC_CACHE and h2["x-content-type-options"] == "nosniff"
        assert h2["content-security-policy"] == h["content-security-policy"]
    # only the tag of the copy this request gets counts (outside review): a gzip tag never answers a plain ask
    _, _, hg, _ = _get(server, path, {"Accept-Encoding": "gzip"})
    _, _, hp, _ = _get(server, path)
    assert hg["etag"] != hp["etag"]
    assert _get(server, path, {"If-None-Match": hg["etag"]})[0] == 200
    assert _get(server, path, {"Accept-Encoding": "gzip", "If-None-Match": "W/" + hg["etag"]})[0] == 304
    assert _get(server, path, {"If-None-Match": '"0000", ' + hp["etag"]})[0] == 304
    code, body, _, _ = _get(server, path, {"If-None-Match": '"not-this-one"'})
    assert code == 200 and body == raw()


def test_a_changed_file_is_sent_again_with_a_new_tag(server, monkeypatch):
    _, _, h, _ = _get(server, "/app.js", {"Accept-Encoding": "gzip"})
    real = srv_mod.web_file
    monkeypatch.setattr(
        srv_mod, "web_file", lambda n: real(n) + b"\n// new version\n" if n == "app.js" else real(n)
    )
    code, body, h2, _ = _get(server, "/app.js", {"Accept-Encoding": "gzip", "If-None-Match": h["etag"]})
    assert code == 200 and h2["etag"] != h["etag"] and gzip.decompress(body).endswith(b"// new version\n")


def test_the_gallery_keeps_its_own_policy_on_a_304(server):
    code, _, h, _ = _get(server, "/kit/gallery.html", {"Accept-Encoding": "gzip"})
    assert code == 200 and h["content-encoding"] == "gzip" and "unsafe-inline" in h["content-security-policy"]
    code, _, h2, _ = _get(
        server, "/kit/gallery.html", {"Accept-Encoding": "gzip", "If-None-Match": h["etag"]}
    )
    assert code == 304 and h2["content-security-policy"] == h["content-security-policy"]


def test_a_tiny_file_is_kept_but_not_compressed(server):
    code, body, h, _ = _get(server, "/logo.svg", {"Accept-Encoding": "gzip"})
    assert code == 200 and "content-encoding" not in h and body == web_file("logo.svg")
    assert (
        h["cache-control"] == STATIC_CACHE
        and _get(server, "/logo.svg", {"If-None-Match": h["etag"]})[0] == 304
    )


def test_a_picture_is_kept_but_not_compressed(server):
    code, body, h, _ = _get(server, "/apple-touch-icon.png", {"Accept-Encoding": "gzip"})
    assert code == 200 and "content-encoding" not in h and body == web_file("apple-touch-icon.png")
    assert h["cache-control"] == STATIC_CACHE and h["etag"]
    assert _get(server, "/apple-touch-icon.png", {"If-None-Match": h["etag"]})[0] == 304


def test_the_page_itself_and_api_answers_are_never_kept(server):
    for path in ("/", "/index.html"):
        code, _, h, _ = _get(server, path, {"Accept-Encoding": "gzip"})
        assert code == 200 and h["cache-control"] == "no-store" and "etag" not in h, path
        assert _get(server, path, {"If-None-Match": "*"})[0] == 200
    code, _, h, _ = _get(server, "/api/state", {"Accept-Encoding": "gzip"})
    assert code == 200 and h["cache-control"] == "no-store" and "etag" not in h


def test_the_compressed_copy_is_made_once_per_content(server, monkeypatch):
    calls = []
    real = gzip.compress
    monkeypatch.setattr(gzip, "compress", lambda *a, **k: calls.append(1) or real(*a, **k))
    srv_mod._GZIPPED.clear()
    for _ in range(3):
        assert _get(server, "/kit/widgets.css", {"Accept-Encoding": "gzip"})[0] == 200
    assert len(calls) == 1


@pytest.mark.parametrize(
    "header,ok",
    [
        ("gzip", True),
        ("gzip, deflate, br, zstd", True),
        ("br;q=1.0, gzip;q=0.8", True),
        ("*", True),
        ("gzip;q=0", False),
        ("gzip; q=0.000", False),
        ("identity", False),
        ("*;q=1, gzip;q=0", False),  # an explicit gzip wins over * (outside review)
        ("gzip;q=0.5, *;q=0", True),
        ("", False),
        (None, False),
    ],
)
def test_accept_encoding(header, ok):
    assert srv_mod._accepts_gzip(header) is ok


# ORCH-3569: over a proxy every "still this?" (304) cost 0.5-1 s, ~100 files six at a time: 15 s before any data.
def _linked(html: bytes) -> list[str]:
    import re

    return re.findall(r'(?:src|href)="([^"#][^"]*)"', html.decode())


def _files(links: list[str]) -> list[str]:
    """The page's own files in the order they load: each bundle opened up into the files it joins."""
    out = []
    for link in links:
        name = link.split("?")[0]
        out.extend(srv_mod.bundle_parts(name) if srv_mod.BUNDLE_NAME.fullmatch(name) else [name])
    return out


def _breaks(links: list[str]) -> list[str]:
    """Why each script tag of the page is not joined to the one before it, in words (ORCH-6581): the two files and
    the name they share, so a page over its limit says at once what to rename."""
    out = []
    for before, link in itertools.pairwise(links):
        group, new = _files([before]), _files([link])[0]
        body = srv_mod.page_asset(new)
        funcs, lexes, _ = srv_mod._names(body)
        why = []
        for name in group:
            f, lx, tested = srv_mod._names(srv_mod.page_asset(name))
            why += [f"`{n.decode()}` is declared in {name} too" for n in sorted((funcs | lexes) & (f | lx))]
            why += [f"{name} asks `typeof {n.decode()}`, declared here" for n in sorted(lexes & tested)]
        if srv_mod._strict(body) != srv_mod._strict(srv_mod.page_asset(group[-1])):
            why.append(f"only one of it and {group[-1]} starts with 'use strict'")
        out.append(f"{new}: " + ("; ".join(why) or f"a tag of its own, or {group[-1]} is one"))
    return out


@pytest.mark.parametrize("page", ["index.html", "signin.html"])
def test_the_page_links_every_own_file_with_its_content_version(page):
    links = _linked(srv_mod.versioned_page(web_file(page)))
    assert len(links) > 3
    for link in links:
        name, _, v = link.partition("?v=")
        if name == srv_mod.APP_MANIFEST:  # ORCH-4388: named after the workspace and the sign-in, never kept
            assert not v, link
            continue
        if srv_mod.BUNDLE_NAME.fullmatch(name):  # a bundle: its name is its content version
            assert (
                name[7 : 7 + srv_mod.VERSION_LEN]
                == srv_mod.content_tag(srv_mod.bundle_body(name))[: srv_mod.VERSION_LEN]
            ), link
            continue
        raw = srv_mod.page_asset(name)
        assert v == srv_mod.content_tag(raw)[: srv_mod.VERSION_LEN], link


@pytest.mark.parametrize("page", ["index.html", "signin.html"])
def test_bundles_run_the_same_files_in_the_same_order_and_mode(page):
    """ORCH-3569 step 4: 68 script tags became about 14 requests. Opened up, the bundles are the page's scripts in
    their order; a bundle is the files joined as they are, all of one mode (strict or not), none that looks at
    document.currentScript, and a tag with attributes (defer) stays its own."""
    import re

    raw = web_file(page)
    before = [m.decode() for m in re.findall(rb'<script src="([^"]+)"', raw)]
    after_links = re.findall(r'<script src="([^"]+)"', srv_mod.versioned_page(raw).decode())
    assert _files(after_links) == before
    bundles = [x for x in after_links if srv_mod.BUNDLE_NAME.fullmatch(x)]
    if page == "index.html":
        assert len(after_links) <= 20 < len(before), (
            f"{len(after_links)} script tags, allowed are 20. A new tag starts at each of these files; "
            "give the newest shared name another name:\n"
            + "\n".join(sorted(_breaks(after_links), key=lambda line: "`" not in line))  # the names first
        )
        assert '<script src="update.js?v=' in srv_mod.versioned_page(raw).decode()  # defer: its own tag
    for name in bundles:
        parts = srv_mod.bundle_parts(name)
        bodies = [srv_mod.page_asset(p) for p in parts]
        assert len(parts) > 1 and srv_mod.bundle_body(name) == b"\n;\n".join(bodies) + b"\n"
        assert len({srv_mod._strict(b) for b in bodies}) == 1, parts
        assert not [p for p, b in zip(parts, bodies) if b"currentScript" in b]


def test_a_broken_bundle_names_the_two_files_and_the_name(monkeypatch):
    """ORCH-6581: "21 scripts, allowed are 20" took half an hour to trace back to one `pressed` in two files."""
    import re

    files = {
        "a.js": b"let pressed = null;\n",
        "b.js": b"const other = typeof later;\n",
        "c.js": b"let pressed = null;\n",  # a.js has it
        "d.js": b"const more = typeof late;\n",
        "e.js": b"const late = 1;\n",  # d.js tests it
        "f.js": b"'use strict';\n",  # another mode
        "g.js": b"'use strict';\ndocument.currentScript;\n",  # always alone
    }
    monkeypatch.setattr(srv_mod, "page_asset", lambda n: files[n])
    html = "".join(f'<script src="{n}"></script>\n' for n in files).encode()
    tags = re.findall(r'<script src="([^"]+)"', srv_mod.bundled_page(html).decode())
    assert _breaks(tags) == [
        "c.js: `pressed` is declared in a.js too",
        "e.js: d.js asks `typeof late`, declared here",
        "f.js: only one of it and e.js starts with 'use strict'",
        "g.js: a tag of its own, or f.js is one",
    ]


def test_a_file_asked_for_with_its_version_is_kept_for_good_and_others_are_checked(server):
    code, html, h, _ = _get(server, "/")
    # the page itself: never kept, always the newest set
    assert code == 200 and h["cache-control"] == "no-store"
    links = [x for x in _linked(html) if "?v=" in x or srv_mod.BUNDLE_NAME.fullmatch(x)]
    assert set(_files(links)) >= {"app.js", "kit/components.js", "pages/review.js", "style.css"}
    for link in links:
        code, _body, h, _ = _get(server, "/" + link, {"Accept-Encoding": "gzip"})
        assert code == 200 and h["cache-control"] == srv_mod.IMMUTABLE, link
        assert "immutable" in srv_mod.IMMUTABLE and "max-age=31536000" in srv_mod.IMMUTABLE
    # an old version (a page from before an update) or none: checked by content hash, as before (ORCH-1664)
    for ask in ("/app.js?v=0000000000000000", "/app.js", "/app.js?x=1"):
        code, _, h, _ = _get(server, ask)
        assert code == 200 and h["cache-control"] == STATIC_CACHE, ask
    assert _get(server, "/bundle-0000000000000000.js")[0] == 404  # no such bundle


def test_a_changed_file_gets_a_new_address_in_the_page(server, monkeypatch):
    def holding(html, file):
        return next(x for x in _linked(html) if file in _files([x]))

    _, before, _, _ = _get(server, "/")
    old = holding(before, "app.js")
    old_body = _get(server, "/" + old)[1]
    real = srv_mod.web_file
    monkeypatch.setattr(srv_mod, "web_file", lambda n: real(n) + b"\n// new\n" if n == "app.js" else real(n))
    _, after, _, _ = _get(server, "/")
    new = holding(after, "app.js")
    assert old != new
    got = _get(server, "/" + new)
    assert got[2]["cache-control"] == srv_mod.IMMUTABLE and got[1].endswith(b"// new\n\n")
    # the old address never answers the new content: a page from before the change gets what it linked
    again = _get(server, "/" + old)
    assert again[1] == old_body or again[2]["cache-control"] == STATIC_CACHE


def test_the_page_files_write_no_debug_line_each(server, monkeypatch):
    seen = []

    class Diag:
        def new_trace(self, *_a):
            pass

        def traceparent(self):
            return None

        def bind(self, *_a):
            pass

        def log(self, ev, lvl="debug", **kv):
            seen.append((ev, kv.get("path")))

    monkeypatch.setattr(srv_mod, "diag", Diag())
    versioned = "/app.js?v=" + srv_mod.content_tag(web_file("app.js"))[: srv_mod.VERSION_LEN]
    for path in ("/app.js", versioned, "/kit/components.js", "/style.css", "/logo.svg", "/pages/review.js"):
        assert _get(server, path)[0] == 200
    assert [s for s in seen if s[0] == "dashboard.request"] == []
    _get(server, "/api/state")  # data is still logged
    assert ("dashboard.request", "/api/state") in seen
    _get(server, "/nope.js")  # and a page file that fails still logs its answer
    assert any(ev == "dashboard.answer" and p == "/nope.js" for ev, p in seen)


def test_the_page_files_never_look_at_the_sign_in_store(server, monkeypatch):
    """ORCH-3631: the sign-in look (key folder, its Windows rights, the session file read twice) cost 0.3-0.5 s per
    file on Windows, ~90 files per load. The page's own files pass without it; data reads still check it."""
    looks = []
    real = srv_mod.Handler._signed_in
    monkeypatch.setattr(srv_mod.Handler, "_signed_in", lambda self: looks.append(self.path) or real(self))
    for path, _ in STATIC:
        assert _get(server, path + "?v=0", {"Accept-Encoding": "gzip"})[0] == 200
    assert _get(server, "/favicon.svg")[0] == 200
    assert looks == []
    _get(server, "/api/state")
    assert "/api/state" in looks


def test_files_that_would_change_when_joined_are_not_joined(monkeypatch):
    """A file joins the bundle before it only when one script behaves as the files did apart: same mode, no top-level
    name declared twice (hoisting), no `typeof` of a later const (dead zone), no currentScript, nothing missing."""
    files = {
        "a.js": b"'use strict';\nfunction one() {}\nconst A = 1;\n",
        "b.js": b"// note\n'use strict'\nconst B = typeof Later;\n",
        "c.js": b"'use strict';\nconst Later = 2;\n",  # b tests it with typeof: a new bundle
        "d.js": b"'use strict';\nfunction one() {}\n",  # c's bundle has no `one`: joins c
        "e.js": b"\xef\xbb\xbf'use strict';\nfunction one() {}\n",  # BOM, strict; `one` again: new bundle
        "f.js": b"function loose() {}\n",  # not strict: new bundle
        "g.js": b"'use strict';\nconst me = document.currentScript;\n",  # alone
        "h.js": b"'use strict' + x;\n",  # not a directive
    }
    monkeypatch.setattr(srv_mod, "page_asset", lambda n: files[n])
    html = "".join(f'<script src="{n}"></script>\n' for n in files).encode()
    import re

    tags = re.findall(r'<script src="([^"]+)"', srv_mod.bundled_page(html).decode())
    groups = [list(srv_mod.bundle_parts(t)) if srv_mod.BUNDLE_NAME.fullmatch(t) else [t] for t in tags]
    assert groups == [["a.js", "b.js"], ["c.js", "d.js"], ["e.js"], ["f.js"], ["g.js"], ["h.js"]]
    assert srv_mod._strict(files["e.js"]) and srv_mod._strict(b"'use strict'\nfoo()")
    assert not srv_mod._strict(files["h.js"])
