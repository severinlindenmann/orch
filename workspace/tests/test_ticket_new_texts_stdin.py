"""ORCH-3417: `orch ticket new --texts-stdin` reads the title, note and done-when as JSON from stdin, so a
text the dashboard sends (a refused password in it too) never shows in the list of running programs. The same
checks run as for the arguments: a secret is refused, Keep it as a key works, a refusal repeats no value."""

import io
import json

import pytest

from orch import cli, keystore

SECRET = "Qz7Xp2mK9-vL4zR8sT-Wn5d"  # made-up value, long enough to be stored
NOTE = f"Send one test order to https://shop.example.com/hook?token={SECRET}\nTell me if it shows up."


@pytest.fixture
def ws(proj, monkeypatch):
    from orch import addons

    base = addons.real_home() / ".orch-test"
    root = base / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (base / "home").mkdir()
    monkeypatch.setenv("ORCH_HOME", str(base / "home"))
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def run(capsys, monkeypatch):
    def _run(*argv, stdin: bytes = b""):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8"))
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return _run


def _texts(**kw) -> bytes:
    return json.dumps(kw).encode()


def test_texts_come_from_stdin(ws, run):
    code, out, err = run(
        "ticket", "new", "--texts-stdin", "--owner", "Sam", "--json",
        stdin=_texts(title="Export für März", note="-n first\nsecond", done_when="The file is there"),
    )  # fmt: skip
    assert code == 0, out + err
    t = json.loads(out)
    assert t["title"] == "Export für März" and t["note"] == "-n first\nsecond"
    assert t["done_when"] == "The file is there" and t["owner"] == "Sam"


def test_empty_note_is_no_note(ws, run):
    code, out, _ = run("ticket", "new", "--texts-stdin", "--json", stdin=_texts(title="T", note=""))
    assert code == 0 and not json.loads(out).get("note")


def test_a_secret_on_stdin_is_refused_and_not_repeated(ws, run):
    code, out, err = run("ticket", "new", "--texts-stdin", stdin=_texts(title="Test the hook", note=NOTE))
    assert code == 2 and "password or secret" in out + err
    assert SECRET not in out + err
    assert not list((ws / ".orch" / "tickets").glob("t_*.json"))


def test_keep_it_as_a_key_with_texts_on_stdin(ws, run):
    code, out, err = run(
        "ticket", "new", "--texts-stdin", "--keep-key", "shop-hook", "--json",
        stdin=_texts(title="Test the hook", note=NOTE),
    )  # fmt: skip
    assert code == 0, out + err
    t = json.loads(out)
    assert "[key shop-hook]" in t["note"] and SECRET not in out + err
    assert keystore.get_value(ws, "shop-hook") == SECRET


@pytest.mark.parametrize(
    "stdin",
    [b"", b"not json", b"[]", _texts(note="no title"), _texts(title=5), _texts(title="T", owner="x"),
     _texts(title="T", note=["a"]), b"\xff\xfe", b"[" * 100_000],
)  # fmt: skip
def test_bad_stdin_is_refused(ws, run, stdin):
    code, out, err = run("ticket", "new", "--texts-stdin", stdin=stdin)
    assert code == 2 and "--texts-stdin" in out + err
    assert not list((ws / ".orch" / "tickets").glob("t_*.json"))


def test_an_empty_title_is_refused(ws, run):
    code, out, err = run("ticket", "new", "--texts-stdin", stdin=_texts(title="  ", note="n"))
    assert code == 2 and not list((ws / ".orch" / "tickets").glob("t_*.json"))


def test_too_long_is_refused(ws, run):
    big = _texts(title="T", note="x" * (3 * 1024 * 1024))  # ORCH-4312: 3 MB for a new ticket (a long text)
    code, out, err = run("ticket", "new", "--texts-stdin", stdin=big)
    assert code == 2 and "too long" in out + err


def test_texts_on_both_ways_are_refused(ws, run):
    for argv in (["Title"], ["--note", "n"], ["--done-when", "d"]):
        code, out, err = run("ticket", "new", "--texts-stdin", *argv, stdin=_texts(title="T"))
        assert code == 2 and "only on stdin" in out + err


def test_a_title_is_still_needed_without_stdin(ws, run):
    code, out, err = run("ticket", "new")
    assert code == 2 and "needs a title" in out + err


# --- orch ticket edit --texts-stdin (ORCH-3417 rest: the ticket page's edits) ---


def _made(run) -> str:
    code, out, err = run(
        "ticket", "new", "--texts-stdin", "--json", stdin=_texts(title="T", note="old", done_when="d")
    )
    assert code == 0, out + err
    return json.loads(out)["id"]


def test_edit_texts_come_from_stdin(ws, run):
    tid = _made(run)
    code, out, err = run(
        "ticket", "edit", tid, "--texts-stdin", "--owner", "Sam", "--json",
        stdin=_texts(title="Export für März", note="-n first\nsecond"),
    )  # fmt: skip
    assert code == 0, out + err
    t = json.loads(out)
    assert t["title"] == "Export für März" and t["note"] == "-n first\nsecond"
    assert t["done_when"] == "d" and t["owner"] == "Sam"  # a text not sent stays


def test_edit_empty_text_clears_it(ws, run):
    tid = _made(run)
    code, out, err = run(
        "ticket", "edit", tid, "--texts-stdin", "--json", stdin=_texts(note="", done_when="")
    )
    assert code == 0, out + err
    t = json.loads(out)
    assert not t.get("note") and not t.get("done_when") and t["title"] == "T"


def test_edit_a_secret_on_stdin_is_refused_and_not_repeated(ws, run):
    tid = _made(run)
    code, out, err = run("ticket", "edit", tid, "--texts-stdin", stdin=_texts(note=NOTE))
    assert code == 2 and SECRET not in out + err
    code, out, _ = run("ticket", "show", tid, "--json")
    assert json.loads(out)["note"] == "old"


@pytest.mark.parametrize(
    "stdin",
    [b"", b"not json", b"[]", b"{}", _texts(title=5), _texts(owner="x"), _texts(note=["a"]), b"\xff\xfe"],
)  # fmt: skip
def test_edit_bad_stdin_is_refused(ws, run, stdin):
    tid = _made(run)
    code, out, err = run("ticket", "edit", tid, "--texts-stdin", stdin=stdin)
    assert code == 2 and "--texts-stdin" in out + err


def test_edit_texts_on_both_ways_are_refused(ws, run):
    tid = _made(run)
    for argv in (["--title", "x"], ["--note", ""], ["--done-when", "d"]):
        code, out, err = run("ticket", "edit", tid, "--texts-stdin", *argv, stdin=_texts(note="n"))
        assert code == 2 and "only on stdin" in out + err


def test_edit_an_empty_title_is_refused(ws, run):
    tid = _made(run)
    code, out, err = run("ticket", "edit", tid, "--texts-stdin", stdin=_texts(title="  "))
    assert code == 2
