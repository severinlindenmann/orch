"""Bugs found by reading the Files add-on a third time (after ORCH-5014 and ORCH-5136). Each test failed on
develop before its fix."""

import json
import threading
import urllib.error
import urllib.request

import pytest
from conftest import write
from orch import pagesession

from orch_files import cli, extract, index, preview, server, walk

WAIT = 60


@pytest.fixture(autouse=True)
def _vouch_key(monkeypatch):
    """The workspace's private vouch key, without a real key folder (as in test_server)."""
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


def get(s, path):
    port = s.server_address[1]
    signed_in = {pagesession.VOUCH_HEADER: pagesession.vouch_key(s.indexer.root)}
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", headers={"Host": f"127.0.0.1:{port}", **signed_in}
    )
    try:
        with urllib.request.urlopen(req, timeout=WAIT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _damage(root):
    """The index file as a crash or a half-finished sync leaves it: bytes that are no database."""
    for p in index.cache_dir(root).glob("index.db*"):
        p.unlink()
    index.db_path(root).write_bytes(b"this is not a search index " * 400)


# 1. A damaged index file stopped Files for good: every pass, every search and `orch files index` ended in
#    "file is not a database" until the person deleted the file by hand. The index says of itself that it
#    "builds itself again".
def test_a_damaged_index_is_built_again(built):
    _damage(built)
    pr = index.refresh(built)
    assert pr.total > 5
    assert "notes.md" in [i["path"] for i in index.search(built, "winter menu")["items"]]


def test_a_damaged_index_does_not_end_the_search_command_in_a_traceback(built, capsys):
    _damage(built)
    assert cli.main(["--dir", str(built), "search", "winter", "menu"]) == 0
    assert "notes.md" in capsys.readouterr().out


# 2. While the index cannot be read (damaged, or being built again after an update), the page's calls got no
#    answer at all: the connection was dropped, and the page could not say "still reading".
def test_page_calls_get_an_answer_while_the_index_cannot_be_read(srv, built):
    _damage(built)
    for path in ("/api/tree", "/api/folder?p=", "/api/tickets", "/api/recent"):
        code, body = get(srv, path)
        assert code == 200 and json.loads(body) == {"ready": False, "building": True}, path


# 3. A web page's title took in every <title> of the page: the names of its drawings (icons) were glued to it.
def test_a_page_title_is_the_first_title_only():
    src = (
        "<html><head><title>Winter menu</title></head><body>"
        '<svg><title>Close</title><path d="M0 0"/></svg><p>Soup</p>'
        "<svg><title>Menu icon</title></svg></body></html>"
    )
    text, title = extract.html_text(src)
    assert title == "Winter menu"
    assert "Soup" in text


# 4. Table cells and the text after a heading were glued into one word: "NameAnna", "CostsWe pay".
def test_page_text_keeps_cells_and_blocks_apart():
    text, _ = extract.html_text(
        "<table><tr><th>Name</th><th>Seats</th></tr><tr><td>Anna</td><td>12</td></tr></table>"
        "<h2>Costs</h2>We pay 4200 francs<ul><li>Rent</li></ul>and more"
    )
    words = text.split()
    assert "Name" in words and "Seats" in words and "Anna" in words and "12" in words
    assert "Costs" in words and "We" in words
    assert "Rent" in words and "and" in words


# 5. A text file in UTF-16 (what Windows PowerShell's `>` and Excel's "Unicode text" write) was not read: not
#    found by its text, shown as "Other file", and sent without the secret check a UTF-8 file gets.
def test_a_utf16_text_file_is_read(ws):
    write(ws, "export.txt", "\ufeffOrder list\r\nQuince jam, 40 jars\r\n".encode("utf-16-le"))
    index.refresh(ws)
    assert [i["path"] for i in index.search(ws, "quince")["items"]] == ["export.txt"]
    item = preview.build(ws, "export.txt")
    assert "Quince jam" in item.get("text", "")


def test_a_utf16_text_file_with_a_key_is_not_served(ws):
    write(ws, "cloud.txt", "\ufeffkey = AKIAIOSFODNN7EXAMPLE\r\n".encode("utf-16-le"))
    index.refresh(ws)
    row = index.one(ws, "cloud.txt")
    assert row["private"]
    assert preview.secret_check(ws, row, (ws / "cloud.txt").read_bytes()) == "secret"


# 6. A .gitignore saved with a byte order mark (Notepad's "UTF-8 with BOM"): its first line was not followed,
#    though git follows it.
def test_gitignore_with_a_byte_order_mark(ws):
    (ws / ".gitignore").write_bytes(b"\xef\xbb\xbf*.log\n!keep.log\n")
    paths = {e.path for e in walk.walk(str(ws))}
    assert "debug.log" not in paths and "keep.log" in paths


# 7. /api/search?limit=<a digit int() refuses, such as ²> answered 500 instead of using the usual limit.
def test_search_limit_with_an_odd_digit(srv):
    code, body = get(srv, "/api/search?q=winter&limit=%C2%B2")
    assert code == 200 and b"notes.md" in body
