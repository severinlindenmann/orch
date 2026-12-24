"""ORCH-5478: the files publish keeps on this computer (link keys, names, view tokens, the record of shares,
pins) are read, changed and written back. Read as empty while another program held the file (antivirus,
OneDrive, a Windows sharing violation), the write saved one new row over everything in it: the keys of every
earlier link were gone, and they exist nowhere else. Now such a file is tried again briefly and then left
alone; the share that already went through still gives its link, with a word on what was not saved."""

import json
from pathlib import Path

import pytest
from test_publish_client import connect, make_app

from orch import publish


@pytest.fixture
def held(monkeypatch):
    """hold(path, times=None): read_text of that file raises a Windows-style sharing violation, `times`
    times (None: every time). The short waits between the tries cost no time here."""
    real = Path.read_text
    left: dict[str, int | None] = {}

    def read_text(self, *a, **kw):
        n = left.get(str(self), 0)
        if n is None or n > 0:
            if n:
                left[str(self)] = n - 1
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(publish.time, "sleep", lambda s: None)

    def hold(path, times=None):
        left[str(path)] = times

    hold.real = real
    return hold


def _share(run, proj, name, *more):
    f = proj / name
    f.write_bytes(name.encode())
    code, out, err = run("publish", "file", str(f), *more, "--json")
    assert code == 0, err
    return json.loads(out)


def _rows(held, path):
    return json.loads(held.real(path, encoding="utf-8"))


def test_a_held_key_file_keeps_the_keys_of_earlier_links(proj, run, pub, held):
    connect(run, pub)
    old = [_share(run, proj, "one.txt")["id"], _share(run, proj, "two.txt")["id"]]
    before = _rows(held, publish._keys_path(proj))
    assert sorted(before) == sorted(old)
    held(publish._keys_path(proj))
    f = proj / "three.txt"
    f.write_bytes(b"three")
    code, out, err = run("publish", "file", str(f))
    assert code == 0, err
    assert "#k=" in out  # the file is shared: the person still gets the link
    assert "could not save the key of this link" in out and "Keep it" in out
    assert _rows(held, publish._keys_path(proj)) == before  # never saved over
    # the name and the record are other files: they took the new link in
    assert len(_rows(held, publish._names_path(proj))) == 3


def test_a_held_names_file_keeps_the_earlier_names(proj, run, pub, held):
    connect(run, pub)
    _share(run, proj, "one.txt")
    before = _rows(held, publish._names_path(proj))
    held(publish._names_path(proj))
    res = _share(run, proj, "two.txt")
    assert res["link"].startswith(res["url"] + "#k=")
    assert "the file's name" in res["warning"] and "Keep it" not in res["warning"]
    assert _rows(held, publish._names_path(proj)) == before
    assert res["id"] in _rows(held, publish._keys_path(proj))  # its key is saved


def test_a_held_record_keeps_the_notes_of_earlier_links(proj, run, pub, held):
    connect(run, pub)
    one = _share(run, proj, "one.txt", "--note", "for the board")["id"]
    before = _rows(held, publish._ledger_path(proj))
    assert before["files"][one]["note"] == "for the board"
    held(publish._ledger_path(proj))
    res = _share(run, proj, "two.txt", "--note", "second")
    assert res["link"].startswith(res["url"] + "#k=")
    assert "its entry in the list of shared links" in res["warning"]
    assert _rows(held, publish._ledger_path(proj)) == before
    # a list (the server's list goes into the record) and a delete leave it alone as well
    assert run("publish", "list")[0] == 0
    assert run("publish", "delete", res["id"])[0] == 0
    assert _rows(held, publish._ledger_path(proj)) == before


def test_a_held_view_token_file_keeps_the_links_of_other_apps(proj, run, pub, held):
    connect(run, pub)
    tokens = publish._tokens_path(proj)
    tokens.parent.mkdir(parents=True, exist_ok=True)
    tokens.write_text(json.dumps({"other-app": "apv_OldTokenOfAnotherApp1"}), encoding="utf-8")
    before = _rows(held, tokens)
    make_app(proj)
    held(tokens)
    code, out, err = run("publish", "app", "myapp")
    assert code == 0, err
    assert "?token=apv_" in out  # the private link is shown this once
    assert "could not save the app's private link" in out
    assert _rows(held, tokens) == before
    code, out, err = run("publish", "settings", "weekly-report", "--new-token", "--json")
    assert code == 0, err
    res = json.loads(out)
    assert res["link"].endswith("/a/weekly-report/?token=apv_New9Token8Fresh7Link6")
    assert "the app's private link" in res["warning"] and "view_token" not in res
    assert run("publish", "settings", "weekly-report", "--no-auth")[0] == 0  # forgets a link: not now
    assert _rows(held, tokens) == before


def test_a_file_held_for_a_moment_is_read_again_and_saved(proj, run, pub, held):
    connect(run, pub)
    one = _share(run, proj, "one.txt")["id"]
    held(publish._keys_path(proj), times=2)
    res = _share(run, proj, "two.txt")
    assert "warning" not in res
    assert sorted(_rows(held, publish._keys_path(proj))) == sorted([one, res["id"]])


def test_a_delete_never_saves_over_a_held_key_file(proj, run, pub, held):
    connect(run, pub)
    one, two = _share(run, proj, "one.txt")["id"], _share(run, proj, "two.txt")["id"]
    before = _rows(held, publish._keys_path(proj))
    held(publish._keys_path(proj))
    assert run("publish", "delete", two)[0] == 0
    assert _rows(held, publish._keys_path(proj)) == before and one in before


def test_a_pin_is_refused_while_the_pins_are_held(proj, run, pub, held):
    connect(run, pub)
    one, two = _share(run, proj, "one.txt")["id"], _share(run, proj, "two.txt")["id"]
    assert run("publish", "pin", one)[0] == 0
    before = _rows(held, publish._pins_path(proj))
    held(publish._pins_path(proj))
    code, out, err = run("publish", "pin", two)
    assert code == 2 and "Try again" in out + err
    assert _rows(held, publish._pins_path(proj)) == before
