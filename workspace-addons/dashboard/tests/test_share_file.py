"""`link.upload` + `link.share`: a file picked in the browser arrives in pieces and goes to `orch publish file` from a
private copy that is removed right after."""

import base64
import json
import os
import subprocess
from pathlib import Path

import pytest

from orch_dashboard import actions


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


UP = "ab" * 16


def upload(root, raw, up=UP, size=None):
    """The file as the page sends it: one `link.upload` per piece."""
    step = actions.SHARE_PIECE
    for at in range(0, len(raw), step):
        args = {"upload": up, "at": at, "size": size or len(raw), "data": b64(raw[at : at + step])}
        assert actions.share_piece(root, "orch", args)[0] == 200


def send(root, name="a.txt", raw=b"x", **kw):
    upload(root, raw)
    return actions.share_file(root, "orch", {"name": name, "upload": UP, **kw})


def left(root):
    folder = root / ".orch" / "run" / "share"
    return list(folder.iterdir()) if folder.exists() else []


@pytest.fixture
def shared(tmp_path, monkeypatch):
    """A fake `orch publish file`: records the argv and what the copy held while it ran."""
    seen = {}
    (tmp_path / ".orch").mkdir(exist_ok=True)  # a workspace always has one

    def fake_run(argv, **kw):
        path = argv[argv.index("file") + 1]
        seen.update(argv=argv, content=Path(path).read_bytes(), mode=oct(os.stat(path).st_mode & 0o777))
        out = json.dumps(
            {"id": "f_abc123", "name": path.rsplit("/", 1)[-1], "link": "https://x/f/f_abc123#k=SECRETKEY"}
        )
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(actions, "_run", fake_run)
    monkeypatch.setattr(actions, "publish_connected", lambda root, orch_bin: True)
    return seen


def test_the_file_is_shared_from_a_private_copy_and_the_link_stays_off_the_page(tmp_path, shared):
    code, text, out = send(tmp_path, "report.html", b"<p>hi</p>", days=30, note="Q3 numbers")
    assert code == 200 and out == {"id": "f_abc123", "name": "report.html"}  # no link, no key
    assert "SECRETKEY" not in json.dumps(out) + text
    assert shared["content"] == b"<p>hi</p>" and shared["mode"] == "0o600"
    assert shared["argv"][:3] == ["orch", "publish", "file"]
    assert shared["argv"][4:] == ["--days", "30", "--note=Q3 numbers", "--json"]
    assert "/.orch/run/share/" in shared["argv"][3]
    assert not left(tmp_path)  # removed again


def test_without_a_choice_it_is_7_days_and_no_note(tmp_path, shared):
    send(tmp_path, note="  ")
    assert shared["argv"][4:] == ["--days", "7", "--json"]


def test_a_note_that_looks_like_an_option_stays_a_note(tmp_path, shared):
    send(tmp_path, note="--permanent")
    assert "--note=--permanent" in shared["argv"] and "--permanent" not in shared["argv"]


def test_a_big_file_arrives_whole_in_pieces(tmp_path, shared, monkeypatch):
    monkeypatch.setattr(actions, "SHARE_PIECE", 1000)
    raw = os.urandom(4321)
    assert send(tmp_path, "scan.pdf", raw)[0] == 200
    assert shared["content"] == raw


def test_a_file_over_the_servers_limit_is_refused_with_the_first_piece(tmp_path, shared, monkeypatch):
    (tmp_path / ".orch" / "secrets").mkdir()
    (tmp_path / ".orch" / "secrets" / "publish.json").write_text('{"max_file_mb": 5}')
    first = {"upload": UP, "at": 0, "size": 6 * 1024 * 1024, "data": b64(b"x")}
    with pytest.raises(actions.BadRequest, match="over 5 MB, the most your sharing server takes"):
        actions.share_piece(tmp_path, "orch", first)
    assert not left(tmp_path)


def test_the_sharing_server_is_asked_once_per_file_not_per_piece(tmp_path, shared, monkeypatch):
    asked = []
    monkeypatch.setattr(actions, "publish_connected", lambda root, orch_bin: not asked.append(1))
    monkeypatch.setattr(actions, "SHARE_PIECE", 10)
    upload(tmp_path, b"x" * 95)
    assert len(asked) == 1


def test_a_share_still_on_its_way_out_is_never_swept(tmp_path, shared):
    """The copy of a big file is in use for up to SHARE_SECONDS; another share meanwhile leaves it alone."""
    upload(tmp_path, b"abc")
    past = __import__("time").time() - actions.SHARE_SECONDS
    os.utime(left(tmp_path)[0], (past, past))
    upload(tmp_path, b"def", up="cd" * 16)
    assert len(left(tmp_path)) == 2


def test_a_piece_sent_twice_is_kept_once_and_a_gap_is_refused(tmp_path, shared):
    a = {"upload": UP, "at": 0, "size": 6, "data": b64(b"abc")}
    for _ in range(2):
        assert actions.share_piece(tmp_path, "orch", a)[0] == 200
    for wrong in ({"at": 4, "data": b64(b"ef")}, {"at": 3, "size": 7}, {"at": 3, "data": b64(b"defg")}):
        with pytest.raises(actions.BadRequest):
            actions.share_piece(tmp_path, "orch", {**a, **wrong})
    actions.share_piece(tmp_path, "orch", {**a, "at": 3, "data": b64(b"def")})
    actions.share_file(tmp_path, "orch", {"name": "a.txt", "upload": UP})
    assert shared["content"] == b"abcdef"


def test_half_a_file_is_never_shared(tmp_path, shared):
    actions.share_piece(tmp_path, "orch", {"upload": UP, "at": 0, "size": 6, "data": b64(b"abc")})
    with pytest.raises(actions.BadRequest, match="stopped half way"):
        actions.share_file(tmp_path, "orch", {"name": "a.txt", "upload": UP})
    with pytest.raises(actions.BadRequest, match="stopped half way"):  # and one that never came
        actions.share_file(tmp_path, "orch", {"name": "a.txt", "upload": "cd" * 16})
    assert not shared and not left(tmp_path)


def test_a_closed_window_removes_what_was_sent(tmp_path, shared):
    upload(tmp_path, b"abc")
    assert len(left(tmp_path)) == 1
    assert actions.share_piece(tmp_path, "orch", {"upload": UP, "drop": True})[0] == 200
    assert not left(tmp_path)


@pytest.mark.parametrize(
    "args",
    [
        {"extra": 1},
        {"upload": "../../x"},
        {"upload": None},
        {"data": "not base64!!"},
        {"data": ""},
        {"size": 0},
        {"at": -1},
        {"at": "0"},
        {"data": b64(b"x" * (actions.SHARE_PIECE + 1)), "size": actions.SHARE_PIECE + 1},
    ],
)
def test_bad_pieces_are_refused_and_nothing_is_kept(tmp_path, shared, args):
    with pytest.raises(actions.BadRequest):
        actions.share_piece(tmp_path, "orch", {"upload": UP, "at": 0, "size": 1, "data": b64(b"x"), **args})
    assert not left(tmp_path)


@pytest.mark.parametrize(
    "args",
    [
        {"extra": 1},
        {"name": ""},
        {"name": ".."},
        {"days": 0},
        {"days": 91},
        {"days": "7"},
        {"note": "n" * 281},
        {"note": 5},
    ],
)
def test_bad_requests_are_refused_and_nothing_runs(tmp_path, shared, args):
    upload(tmp_path, b"x")
    with pytest.raises(actions.BadRequest):
        actions.share_file(tmp_path, "orch", {"name": "a.txt", "upload": UP, **args})
    assert not shared


def test_a_path_in_the_name_is_cut_to_the_file_name(tmp_path, shared):
    send(tmp_path, "../../etc/passwd")
    assert shared["argv"][3].endswith("/passwd") and "/.orch/run/share/" in shared["argv"][3]


def test_sharing_must_be_set_up(tmp_path, shared, monkeypatch):
    monkeypatch.setattr(actions, "publish_connected", lambda root, orch_bin: False)
    with pytest.raises(actions.BadRequest, match="not set up"):
        actions.share_piece(tmp_path, "orch", {"upload": UP, "at": 0, "size": 1, "data": b64(b"x")})
    with pytest.raises(actions.BadRequest, match="not set up"):
        actions.share_file(tmp_path, "orch", {"name": "a.txt", "upload": UP})
    assert not shared


def test_a_refusal_comes_back_as_plain_words_and_the_copy_is_still_removed(tmp_path, monkeypatch):
    (tmp_path / ".orch").mkdir(exist_ok=True)
    monkeypatch.setattr(actions, "publish_connected", lambda root, orch_bin: True)
    monkeypatch.setattr(
        actions,
        "_run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "Refused: The file is too big.\n"),
    )
    code, text, out = send(tmp_path)
    assert code == 422 and text == "The file is too big." and out is None
    assert not any((tmp_path / ".orch" / "run" / "share").iterdir())


def test_the_op_is_one_of_the_big_ones_and_goes_around_the_argv_table():
    from orch_dashboard import server

    assert "link.upload" in server.BIG_OPS and "link.share" not in server.BIG_OPS
    assert not {"link.upload", "link.share"} & set(actions.OPS)


def test_a_link_planted_in_the_way_refuses_and_writes_nothing(tmp_path, shared):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / ".orch" / "run").mkdir(parents=True)
    (tmp_path / ".orch" / "run" / "share").symlink_to(elsewhere)
    with pytest.raises(actions.BadRequest):
        send(tmp_path)
    assert not shared and list(elsewhere.iterdir()) == []


def test_stale_copies_are_swept_but_fresh_ones_stay(tmp_path, shared):
    share = tmp_path / ".orch" / "run" / "share"
    share.mkdir(parents=True)
    old, fresh = share / "s-old", share / "s-fresh"
    for d in (old, fresh):
        d.mkdir()
        (d / "x").write_text("x")
    past = __import__("time").time() - actions.SHARE_SECONDS - 120
    os.utime(old, (past, past))
    send(tmp_path)
    assert not old.exists() and fresh.exists()


def test_an_unusable_run_folder_fails_closed_in_plain_words(tmp_path, shared, monkeypatch):
    def boom(root, name):
        raise OSError("disk says no")

    monkeypatch.setattr(actions.runfiles, "run_dir", boom)
    with pytest.raises(actions.BadRequest, match="can't be used"):
        send(tmp_path)
    assert not shared


# over 120 characters: the name was cut there, and the ending the secrets rule looks at with it
LONG_KEY = "k" * 118 + ".pem"


@pytest.mark.parametrize(
    "name", [".env", ".env.local", ".netrc", LONG_KEY, "Angebot Zürich Größe (Entwurf).md"]
)
def test_the_command_gets_exactly_the_picked_name(tmp_path, shared, name):
    """ORCH-5075: the dot of `.env` was cut off before `orch publish file` could refuse it, and umlauts and
    brackets became `_`. The rule itself runs in workspace/tests/test_dashboard_share.py (the real command)."""
    send(tmp_path, name)
    assert Path(shared["argv"][3]).name == name


@pytest.mark.parametrize("name", ["a\nb.txt", "a\x1b[2J.txt", "\ud800.txt", "ü" * 128, ".", "x/ "])
def test_a_name_that_cannot_be_kept_is_refused_and_never_changed(tmp_path, shared, name):
    with pytest.raises(actions.BadRequest):
        send(tmp_path, name)
    assert not shared


@pytest.mark.parametrize("name", ["a:b.txt", "what?.txt", ".env.", "a.txt "])
def test_windows_refuses_names_it_would_change(name):
    assert actions._share_name(name, windows=False) == name
    with pytest.raises(actions.BadRequest, match="Windows"):
        actions._share_name(name, windows=True)
