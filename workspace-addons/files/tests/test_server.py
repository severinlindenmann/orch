import json
import threading
import urllib.error
import urllib.request

import pytest

from orch_files import index, preview, server, state

# An answer takes milliseconds; a starved CI machine once took over 5 s for one (ORCH-4765). Only a hang gets here.
WAIT = 60


@pytest.fixture(autouse=True)
def _vouch_key(monkeypatch):
    """The workspace's private vouch key, without a real key folder (its own tests: test_vouched_for in core)."""
    from orch import pagesession

    monkeypatch.setattr(
        pagesession, "vouch_key", lambda root, create=False: "workspace-vouch-key-" + "k" * 30
    )


@pytest.fixture
def srv(built):
    s = server.make_server(built, 0, background=False)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()
    s.server_close()


def vouch(s, act=True):
    """What the dashboard sends for a signed-in person who may act (or, act=False, who only reads)."""
    from orch import pagesession

    root = s.indexer.root
    key = pagesession.vouch_key(root)
    if act:
        return {pagesession.VOUCH_HEADER: key}
    return {pagesession.READ_VOUCH_HEADER: pagesession.read_vouch_key(root)}


def get(s, path, headers=None, signed_in=True):
    port = s.server_address[1]
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        headers={
            "Host": f"127.0.0.1:{port}",
            **(vouch(s, act=False) if signed_in else {}),
            **(headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=WAIT) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def post(s, body, headers=None, who=None):
    port = s.server_address[1]
    data = json.dumps(body).encode()
    h = {
        "Content-Type": "application/json",
        "Origin": f"http://127.0.0.1:{port}",
        "Sec-Fetch-Site": "same-origin",
        **(vouch(s) if who is None else who),
        **(headers or {}),
    }
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/act", data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=WAIT) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_page_and_kit(srv):
    code, _h, body = get(srv, "/", {"X-Forwarded-Prefix": "/addon/files"})
    assert code == 200 and b'data-prefix="/addon/files"' in body and b"/addon/files/web/files.js" in body
    code, _, body = get(srv, "/", {"X-Forwarded-Prefix": "/evil/../x"})
    assert b'data-prefix=""' in body
    assert get(srv, "/web/files.js")[0] == 200
    assert get(srv, "/kit/results.js")[0] == 200
    assert get(srv, "/kit/../server.py")[0] == 404


def test_first_paint_shows_the_skeleton_not_empty_panes(srv):
    # E2E r12 #18: the three panes showed empty (or the page body nothing) for 1-3 s before the folders came
    _code, _h, body = get(srv, "/")
    html = body.decode()
    start = html.index('id="files"')
    tag = html[html.rindex("<", 0, start) : html.index(">", start) + 1]
    assert " hidden" not in tag and 'aria-busy="true"' in tag
    for pane in ('id="files-tree"', 'id="files-list"', 'id="files-preview"'):
        part = html[html.index(pane) :]
        part = part[: part.index("</")]
        assert 'class="skeleton' in part, pane
    js = get(srv, "/web/files.js")[2].decode()
    assert "removeAttribute('aria-busy')" in js


def test_reads(srv):
    st = json.loads(get(srv, "/api/status")[2])
    assert st["ready"] and st["total"] >= 10 and st["workspace"] == "Demo"
    assert st["folder"].endswith("Demo"), "the empty state names where the folder is (ORCH-3746)"
    tree = json.loads(get(srv, "/api/tree")[2])
    assert any(f["path"] == "Finance" for f in tree["folders"])
    fin = json.loads(get(srv, "/api/folder?p=Finance")[2])
    assert {f["name"] for f in fin["files"]} == {"summary.md", "budget-2027.xlsx"} and fin["total"] == 2
    page = json.loads(get(srv, "/api/folder?p=Finance&offset=1&limit=1&sort=size&dir=desc")[2])
    assert page["total"] == 2 and len(page["files"]) == 1 and page["offset"] == 1
    assert get(srv, "/api/folder?p=Finance&offset=99999999999999999999999")[0] == 200
    assert get(srv, "/api/folder?p=Finance&offset=%C2%B2")[0] == 200  # a digit that is not 0-9: the default
    assert "rev" in st
    groups = json.loads(get(srv, "/api/tickets")[2])["groups"]
    assert [g["id"] for g in groups] == ["working", "review", "earlier"]
    tid = groups[0]["tickets"][0]["id"]
    files = json.loads(get(srv, "/api/ticket-files?ids=" + tid)[2])["files"]
    assert list(files) == [tid] and len(files[tid]) == groups[0]["tickets"][0]["count"]
    res = json.loads(get(srv, "/api/search?q=m%C3%BCller")[2])
    assert res["items"][0]["path"] == "Finance/summary.md"


def test_previews_per_kind(srv):
    def pv(p):
        return json.loads(get(srv, "/api/preview?p=" + urllib.request.quote(p, safe=""))[2])

    md = pv("Finance/summary.md")
    assert md["type"] == "md" and "Müller" in md["text"] and md["download"].endswith("dl=1")
    sheet = pv("Finance/budget-2027.xlsx")
    assert (
        sheet["type"] == "table" and sheet["rows"][1] == ["Rent", "54,000"] and sheet["sheets"] == ["Prices"]
    )
    word = pv("Sales/offer.docx")
    assert word["type"] == "md" and "Hotel Seeblick" in word["text"]
    assert word["name"] == "Offer for Hotel Seeblick"  # a Word file's first line is its title
    pic = pv("Marketing/photo.png")
    assert pic["type"] == "picture" and pic["src"].startswith("api/file?p=")
    page = pv("Sales/page.html")
    # its text, not its address: this page is sandboxed, so a file only this site may frame stays an empty box
    assert page["type"] == "page" and page["html"].startswith("<") and "src" not in page
    env = pv("prod.env")
    assert env["private"] and "text" not in env and env["download"] is None
    assert get(srv, "/api/preview?p=nope.md")[0] == 404
    (
        srv.indexer.root / "Finance" / "summary.md"
    ).unlink()  # deleted; the list is read again later (ORCH-6751)
    gone = pv("Finance/summary.md")
    assert gone["state"] == "gone" and "download" not in gone and "href" not in gone


def test_a_table_saved_by_a_windows_excel_is_a_table_with_its_letters(built):
    """ORCH-6583: "Jürg;95" in Windows letters was shown as an unknown file."""
    (built / "Finance/umsatz.csv").write_bytes("Name;Betrag\r\nJürg;95\r\n".encode("cp1252"))
    (built / "Finance/broken.csv").write_bytes(b"\x00\x01\xfc")
    index.refresh(built)
    item = preview.build(built, "Finance/umsatz.csv")
    assert (item["type"], item["text"]) == ("table", "Name;Betrag\r\nJürg;95\r\n")
    assert preview.build(built, "Finance/broken.csv")["type"] == "file"


def test_preview_cache_and_cap(built):
    first = preview.build(built, "Finance/budget-2027.xlsx")
    assert list(preview.thumbs_dir(built).glob("*.json"))
    assert preview.build(built, "Finance/budget-2027.xlsx") == first
    assert preview.trim(built, cap=0) >= 1
    assert not list(preview.thumbs_dir(built).glob("*.json"))


def test_files_are_served_sandboxed_and_private_ones_never(srv):
    code, h, _ = get(srv, "/api/file?p=Sales%2Fpage.html")
    assert code == 200 and h["Content-Security-Policy"].startswith("sandbox")
    assert h["X-Content-Type-Options"] == "nosniff"
    code, h, _body = get(srv, "/api/file?p=Finance%2Fsummary.md&dl=1")
    assert (
        code == 200
        and "attachment" in h["Content-Disposition"]
        and h["Content-Type"] == "application/octet-stream"
    )
    assert get(srv, "/api/file?p=prod.env")[0] == 404
    assert get(srv, "/api/file?p=node_modules%2Fpkg%2Findex.js")[0] == 404  # not in the index
    assert get(srv, "/api/file?p=..%2F..%2Fetc%2Fpasswd")[0] == 404


def test_reads_need_the_dashboards_word_on_this_computer_too(srv):
    """ORCH-4975: a program on this computer sets Host and Sec-Fetch-Site freely; only the vouch opens /api/."""
    paths = (
        "status",
        "tree",
        "folder?p=Finance",
        "tickets",
        "ticket-files?ids=t_abc123",
        "search?q=a",
        "recent",
    )
    paths += ("new", "starred", "preview?p=notes.md", "file?p=notes.md")
    for p in paths:
        code, _h, body = get(srv, "/api/" + p, signed_in=False)
        assert code == 403 and body.startswith(b"Sign in to "), p
        assert get(srv, "/api/" + p, {"X-Orch-Reader": "guess", "X-Orch-Person": "guess"})[0] == 403, p
        assert get(srv, "/api/" + p)[0] == 200, p
        assert get(srv, "/api/" + p, vouch(srv), signed_in=False)[0] == 200, p
    for p in ("/", "/web/files.js", "/kit/tokens.css"):
        assert get(srv, p, signed_in=False)[0] == 200, p


def test_a_click_needs_the_word_of_someone_who_may_act(srv, built):
    body = {"op": "show_ignored", "args": {"on": True}}
    reader = vouch(srv, act=False)
    assert post(srv, body, who={})[0] == 403
    assert post(srv, body, who=reader)[0] == 403
    assert (
        post(srv, body, who={"X-Orch-Person": reader["X-Orch-Reader"]})[0] == 403
    )  # a reader's word never acts
    assert state.load(built)["show_ignored"] is False
    assert post(srv, body)[0] == 200


def test_fence_refuses_other_sites(srv):
    port = srv.server_address[1]
    assert get(srv, "/api/status", {"Host": "evil.example"})[0] == 403
    assert get(srv, "/api/status", {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert (
        post(srv, {"op": "star", "args": {"path": "notes.md"}}, {"Origin": "http://evil.example"})[0] == 403
    )
    assert post(srv, {"op": "star", "args": {"path": "notes.md"}}, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert (
        post(srv, {"op": "star", "args": {"path": "notes.md"}}, {"Origin": f"http://127.0.0.1:{port}"})[0]
        == 200
    )


def test_star_and_unstar(srv, built):
    assert post(srv, {"op": "star", "args": {"path": "notes.md"}}) == (200, {"result": {"stars": 1}})
    starred = json.loads(get(srv, "/api/starred")[2])["files"]
    assert [f["path"] for f in starred] == ["notes.md"]
    assert post(srv, {"op": "unstar", "args": {"path": "notes.md"}}) == (200, {"result": {"stars": 0}})
    assert post(srv, {"op": "star", "args": {"path": "missing.md"}})[0] == 404
    assert post(srv, {"op": "delete", "args": {"path": "notes.md"}})[0] == 400
    assert post(srv, {"op": "star", "args": {"path": "notes.md"}, "x": 1})[0] == 400


def test_show_ignored_switch(srv, built):
    from orch_files import index

    st = json.loads(get(srv, "/api/status")[2])
    assert st["show_ignored"] is False and st["ignored_shown"] is False
    assert post(srv, {"op": "show_ignored", "args": {"on": "yes"}})[0] == 400
    assert post(srv, {"op": "show_ignored", "args": {"on": True}}) == (
        200,
        {"result": {"show_ignored": True}},
    )
    assert state.load(built)["show_ignored"] is True
    st = json.loads(get(srv, "/api/status")[2])
    assert st["show_ignored"] is True and st["ignored_shown"] is False  # not read again yet
    index.refresh(built)
    st = json.loads(get(srv, "/api/status")[2])
    assert st["ignored_shown"] is True
    assert index.one(built, "debug.log") is not None  # a file the .gitignore names
    assert index.one(built, "node_modules/pkg/index.js") is None  # program folders stay out
    post(srv, {"op": "star", "args": {"path": "notes.md"}})
    assert state.load(built)["show_ignored"] is True  # a star keeps the switch
    assert post(srv, {"op": "show_ignored", "args": {"on": False}})[0] == 200
    index.refresh(built)
    assert index.one(built, "debug.log") is None


def test_new_for_you_counts_from_the_last_visit(srv, built):
    state.page_opened(built, now=1_000)
    state.page_opened(built, now=1_790_000_050)  # a later visit: news since 1000
    st = json.loads(get(srv, "/api/status")[2])
    assert st["new"] >= 10
    state.page_opened(built, now=1_790_000_060)  # the same visit: unchanged
    assert state.load(built)["prev_seen"] == 1_000


def test_other_methods_refused(srv):
    port = srv.server_address[1]
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/status", method="DELETE")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=WAIT)
    assert e.value.code in (403, 405)


def test_a_text_the_secret_check_flags_is_never_shown(srv, built, monkeypatch):
    from conftest import write

    from orch_files import index

    write(built, "Finance/notes-for-later.txt", "aws AKIAIOSFODNN7EXAMPLE\n")
    with monkeypatch.context() as m:
        m.setattr(index, "_read_texts", lambda *a, **k: None)
        index.refresh(built)  # listed by name, text not read yet
    pv = json.loads(get(srv, "/api/preview?p=Finance%2Fnotes-for-later.txt")[2])  # not read by the index yet
    assert pv.get("private") and "text" not in pv
    index.refresh(built)
    assert get(srv, "/api/file?p=Finance%2Fnotes-for-later.txt")[0] == 404
    row = index.one(built, "Finance/notes-for-later.txt")
    assert row["private"]


def test_a_file_over_the_limit_offers_no_download(srv, built):
    from orch_files import index

    with open(built / "Marketing" / "tour.mp4", "wb") as f:
        f.truncate(preview.SERVE_LIMIT + 1)
    index.refresh(built)
    pv = json.loads(get(srv, "/api/preview?p=Marketing%2Ftour.mp4")[2])
    assert pv["too_big"] and pv["download"] is None and "src" not in pv
    assert get(srv, "/api/file?p=Marketing%2Ftour.mp4")[0] == 413


def test_office_files_with_a_secret_are_neither_shown_nor_served(srv, built, monkeypatch):
    from conftest import docx, write, xlsx

    from orch_files import index

    write(built, "Sales/keys.docx", docx(["Access", "AKIAIOSFODNN7EXAMPLE"]))
    write(built, "Sales/keys.xlsx", xlsx([["key"], ["AKIAIOSFODNN7EXAMPLE"]]))
    with monkeypatch.context() as m:
        m.setattr(index, "_read_texts", lambda *a, **k: None)
        index.refresh(built)  # listed, text not read yet: the request-time check must hold on its own
    for p in ("Sales%2Fkeys.docx", "Sales%2Fkeys.xlsx"):
        pv = json.loads(get(srv, "/api/preview?p=" + p)[2])
        assert pv.get("private") and pv["download"] is None and "rows" not in pv and "text" not in pv
        assert get(srv, "/api/file?p=" + p)[0] == 404


def _zip_with(extra: dict, base: bytes) -> bytes:
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(out, "w") as dst:
        for i in src.infolist():
            dst.writestr(i.filename, src.read(i.filename))
        for name, body in extra.items():
            dst.writestr(name, body)
    return out.getvalue()


def _pdf(content: bytes) -> bytes:
    import zlib

    z = zlib.compress(content)
    return (
        b"%PDF-1.4\n1 0 obj\n<< /Length "
        + str(len(z)).encode()
        + b" /Filter /FlateDecode >>\nstream\n"
        + z
        + b"\nendstream\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )


def test_every_part_of_office_files_and_pdfs_is_checked(srv, built, monkeypatch):
    from conftest import docx, write, xlsx

    from orch_files import index

    key = "AKIAIOSFODNN7EXAMPLE"
    plain, book = docx(["Hello"]), xlsx([["a"], ["b"]])
    cases = {
        "hdr.docx": _zip_with(
            {"word/header1.xml": f"<w:hdr xmlns:w='x'><w:p><w:t>{key}</w:t></w:p></w:hdr>"}, plain
        ),
        "split.docx": _zip_with({"word/footer1.xml": "<f><t>AKIAIOSF</t><t>ODNN7EXAMPLE</t></f>"}, plain),
        "cmt.docx": _zip_with({"word/comments.xml": f"<c><t>{key}</t></c>"}, plain),
        "sheet2.xlsx": _zip_with(
            {"xl/worksheets/sheet2.xml": f"<worksheet><c><v>{key}</v></c></worksheet>"}, book
        ),
        "shared.xlsx": _zip_with({"xl/sharedStrings.xml": f"<sst><si><t>{key}</t></si></sst>"}, book),
        "doc.pdf": _pdf(f"BT ({key}) Tj ET".encode()),
        "kern.pdf": _pdf(b"BT [(AKIAIOSF)-20(ODNN7EXAMPLE)] TJ ET"),
        "broken.pdf": b"%PDF-1.4\n1 0 obj\n<< /Filter /FlateDecode >>\nstream\nnot zlib\nendstream\n",
        "cut.docx": plain[:40],
    }
    for name, data in cases.items():
        write(built, "Sales/" + name, data)
    with monkeypatch.context() as m:
        m.setattr(index, "_read_texts", lambda *a, **k: None)
        index.refresh(built)
    for name in cases:
        p = "Sales%2F" + name
        assert get(srv, "/api/file?p=" + p)[0] == 404, name
    assert b"could not be checked" in get(srv, "/api/file?p=Sales%2Fbroken.pdf")[2]
    index.refresh(built)
    assert all(index.one(built, "Sales/" + n)["private"] for n in cases)


def test_clean_office_files_and_pdfs_pass(srv, built):
    from conftest import docx, write, xlsx

    from orch_files import index

    write(built, "Sales/ok.docx", _zip_with({"word/header1.xml": "<h><t>Seeblick</t></h>"}, docx(["Hello"])))
    write(built, "Sales/ok.xlsx", xlsx([["a"], ["b"]]))
    write(built, "Sales/ok.pdf", _pdf(b"BT (Breakfast for 60 guests) Tj ET"))
    index.refresh(built)
    for n in ("ok.docx", "ok.xlsx", "ok.pdf"):
        assert get(srv, "/api/file?p=Sales%2F" + n)[0] == 200, n


def test_zip_files_and_drawings_are_checked_before_they_are_served(srv, built, monkeypatch):
    import io
    import zipfile

    from conftest import write

    from orch_files import index

    key = "AKIAIOSFODNN7EXAMPLE"

    def make(parts):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n, body in parts.items():
                z.writestr(n, body)
        return b.getvalue()

    bad = {
        "leak.zip": make({"a/readme.txt": "hello", "a/deep/notes.txt": f"key {key}"}),
        "leak.svg": f"<svg xmlns='x'><text>{key}</text></svg>".encode(),
        "cut.zip": b"PK\x03\x04 not really a zip",
    }
    good = {
        "ok.zip": make({"a.txt": "Breakfast for 60"}),
        "ok.svg": b"<svg xmlns='x'><text>Menu</text></svg>",
    }
    for name, data in {**bad, **good}.items():
        write(built, "Sales/" + name, data)
    with monkeypatch.context() as m:
        m.setattr(index, "_read_texts", lambda *a, **k: None)
        index.refresh(built)
    for name in bad:
        assert get(srv, "/api/file?p=Sales%2F" + name)[0] == 404, name
    for name in good:
        assert get(srv, "/api/file?p=Sales%2F" + name)[0] == 200, name


def test_a_star_that_cannot_be_saved_answers(srv, built, monkeypatch):
    """ORCH-3796: an OSError while saving a star ended the request with no answer."""

    def full(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(state, "_save", full)
    code, text = post(srv, {"op": "star", "args": {"path": "notes.md"}})
    assert code == 500 and "could not be saved" in text


def test_stop_of_a_crashed_page_says_it_was_not_running(tmp_path):
    """ORCH-5249: the recorded process is gone (crash, restart of the computer); stop said 'not verified'."""
    import subprocess
    import sys

    from orch_files import service

    (tmp_path / ".orch").mkdir()
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    rec = {"pid": p.pid, "port": 8430, "nonce": "a" * 32, "started": "gone"}
    service.runfiles.write_json(service._dir(tmp_path) / "server.json", rec)
    assert service.stop(tmp_path) == "not running"
    assert not (service._dir(tmp_path) / "server.json").exists()
