"""ORCH-1664: every page load sent the page's own files again (about 2.6 MB, no-store, not compressed: 15 s on a slow
link). Now they are kept by the browser and checked by content hash (ETag + no-cache, 304 when unchanged), and text
goes gzip-compressed when the browser accepts it. The page itself and every /api/ answer are still never kept."""

import gzip
import http.client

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


@pytest.mark.parametrize("page", ["index.html", "signin.html"])
def test_the_page_links_every_own_file_with_its_content_version(page):
    links = _linked(srv_mod.versioned_page(web_file(page)))
    assert len(links) > 10
    for link in links:
        name, _, v = link.partition("?v=")
        raw = srv_mod.page_asset(name)
        assert v == srv_mod.content_tag(raw)[: srv_mod.VERSION_LEN], link


def test_a_file_asked_for_with_its_version_is_kept_for_good_and_others_are_checked(server):
    code, html, h, _ = _get(server, "/")
    assert code == 200 and h["cache-control"] == "no-store"  # the page itself: never kept, always the newest set
    links = [x for x in _linked(html) if "?v=" in x]
    assert {x.split("?")[0] for x in links} >= {"app.js", "kit/components.js", "pages/review.js", "style.css"}
    for link in links:
        code, body, h, _ = _get(server, "/" + link, {"Accept-Encoding": "gzip"})
        assert code == 200 and h["cache-control"] == srv_mod.IMMUTABLE, link
        assert "immutable" in srv_mod.IMMUTABLE and "max-age=31536000" in srv_mod.IMMUTABLE
    # an old version (a page from before an update) or none: checked by content hash, as before (ORCH-1664)
    for ask in ("/app.js?v=0000000000000000", "/app.js", "/app.js?x=1"):
        code, _, h, _ = _get(server, ask)
        assert code == 200 and h["cache-control"] == STATIC_CACHE, ask


def test_a_changed_file_gets_a_new_address_in_the_page(server, monkeypatch):
    _, before, _, _ = _get(server, "/")
    real = srv_mod.web_file
    monkeypatch.setattr(srv_mod, "web_file", lambda n: real(n) + b"\n// new\n" if n == "app.js" else real(n))
    _, after, _, _ = _get(server, "/")
    old = next(x for x in _linked(before) if x.startswith("app.js?v="))
    new = next(x for x in _linked(after) if x.startswith("app.js?v="))
    assert old != new
    assert _get(server, "/" + old)[2]["cache-control"] == STATIC_CACHE  # the old address is no longer kept for good
    assert _get(server, "/" + new)[2]["cache-control"] == srv_mod.IMMUTABLE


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
    for path in ("/app.js", "/kit/components.js", "/style.css", "/logo.svg", "/pages/review.js"):
        assert _get(server, path)[0] == 200
    assert [s for s in seen if s[0] == "dashboard.request"] == []
    _get(server, "/api/state")  # data is still logged
    assert ("dashboard.request", "/api/state") in seen
    _get(server, "/nope.js")  # and a page file that fails still logs its answer
    assert any(ev == "dashboard.answer" and p == "/nope.js" for ev, p in seen)


def test_the_server_leaves_the_macos_background_band(monkeypatch):
    calls = []
    monkeypatch.setattr(srv_mod.os, "setpriority", lambda *a: calls.append(a), raising=False)
    monkeypatch.setattr(srv_mod.sys, "platform", "darwin")
    assert srv_mod.leave_background() is True and calls == [(srv_mod.PRIO_DARWIN_PROCESS, 0, 0)]
    monkeypatch.setattr(srv_mod.os, "setpriority", lambda *a: (_ for _ in ()).throw(OSError(1, "no")))
    assert srv_mod.leave_background() is False  # never stops the start
    calls.clear()
    monkeypatch.setattr(srv_mod.sys, "platform", "linux")
    assert srv_mod.leave_background() is False and calls == []


def test_serve_leaves_the_background_band_before_it_listens():
    import inspect

    from orch_dashboard import cli

    src = inspect.getsource(cli)
    assert src.index("leave_background()") < src.index("srv = make_server(")
