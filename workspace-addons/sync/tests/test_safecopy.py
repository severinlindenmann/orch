"""ORCH-4876: the encrypted copy in a folder the person picks, and getting it back into an empty workspace."""

import io
import json
import os
import subprocess

import pytest

from orch_sync import cli, loop, needs, orchcli, repo, safecopy, service, step

T = "t_abc123"
DAY = 24 * 3600
NOW = 1_800_000_000.0


@pytest.fixture
def work(root, tmp_path):
    """A workspace with a ticket, its file and evidence, a chat, and things that must never leave."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    files = {
        "ticket-counter.json": b'{"next": 8}',
        f"tickets/{T}.json": json.dumps({"id": T, "key": "ABC-7", "title": "Pricing for Zürich"}).encode(),
        f"tickets/{T}/artifacts/offer äöü & more.txt": b"the offer",
        f"tickets/{T}/evidence/proof.png": os.urandom(3000),
        f"tickets/{T}/evidence/empty.txt": b"",
        "evidence/run/notes.md": b"notes",
        "chat/2026-12-20.json": b'{"messages": ["hello"]}',
    }
    never = {
        "secrets/relay.json": b"TOKEN-SECRET",
        "config.toml": b"# SETTING-SECRET\n",
        "me/me.md": b"PRIVATE",
        f"tickets/{T}/artifacts/.env": b"ENV-SECRET",
        f"tickets/{T}/artifacts/credentials/note.txt": b"FOLDER-SECRET",
        f"tickets/{T}.lock": b"lock",
    }
    for rel, data in (files | never).items():
        p = root / ".orch" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    (tmp_path / "My Cloud Drive").mkdir()
    return root, files, tmp_path / "My Cloud Drive"


@pytest.fixture
def empty(tmp_path):
    new = tmp_path / "new computer"
    (new / ".orch").mkdir(parents=True)
    return new


def content(root):
    base = root / ".orch"
    return {
        p.relative_to(base).as_posix(): p.read_bytes()
        for top in ("tickets", "evidence", "chat", "ticket-counter.json")
        for p in ([base / top] if (base / top).is_file() else (base / top).rglob("*"))
        if p.is_file()
    }


def made(work, now=NOW):
    root, _, folder = work
    safecopy.turn_on(root, folder, now)
    safecopy.run(root, now)
    return next(folder.glob("orch-copy-*")), safecopy.recovery_code(root)


def test_a_copy_restored_into_an_empty_workspace_is_the_same(work, empty):
    root, files, folder = work
    _target, code = made(work)
    r = safecopy.restore(empty, folder, code)
    assert content(empty) == files
    assert (r["tickets"], r["files"], r["failed"], r["kept"]) == (1, len(files), [], [])
    assert not list((empty / ".orch").glob(".tmp-*"))
    assert not (empty / ".orch/secrets").exists() and not (empty / ".orch/config.toml").exists()
    assert safecopy.status(root)["left_out"] == 2  # .env and the credentials folder


def test_the_folder_shows_no_content_no_names_and_no_code(work):
    _root, _files, folder = work
    _target, code = made(work)
    stored = [p for p in folder.rglob("*") if p.is_file()]
    everything = b"\n".join(p.read_bytes() + str(p.relative_to(folder)).encode() for p in stored)
    for word in (b"Pricing", b"the offer", b"offer", b"hello", b"SECRET", b"PRIVATE", T.encode()):
        assert word not in everything
    assert code.encode() not in everything and code.replace("-", "").encode() not in everything


def test_the_code_works_as_a_person_types_it_and_a_wrong_one_changes_nothing(work, empty):
    _, files, folder = work
    _, code = made(work)
    with pytest.raises(repo.Refused, match="not a recovery code"):
        safecopy.restore(empty, folder, "hello")
    wrong = ("B" if code[0] == "A" else "A") + code[1:]
    with pytest.raises(repo.Refused, match="does not fit"):
        safecopy.restore(empty, folder, wrong)
    assert content(empty) == {}
    typed = code.lower().replace("-", " ").replace("o", "0").replace("i", "1")
    safecopy.restore(empty, folder, typed)
    assert content(empty) == files


def test_a_workspace_with_tickets_is_never_restored_over(work):
    root, files, folder = work
    _, code = made(work)
    with pytest.raises(repo.Refused, match="already has tickets"):
        safecopy.restore(root, folder, code)
    assert files.items() <= content(root).items()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file rights")
def test_restored_files_are_private(work, empty):
    _, _, folder = work
    _, code = made(work)
    safecopy.restore(empty, folder, code)
    assert {(empty / ".orch" / f).stat().st_mode & 0o777 for f in content(empty)} == {0o600}


def test_another_computers_history_line_stays_unverified_after_a_restore(root, empty, tmp_path):
    """Sync was on: a line that came from elsewhere must not read as this person's own in the restored workspace."""
    from orch import history, tickets
    from test_step import NOW as AT
    from test_step import configure, save, success, ticket

    configure(root)
    save(root, value=ticket())
    success(root)
    tickets.log(root, T, "my words", "human:lindenmann")
    p = root / f".orch/tickets/{T}.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["history"].append({"at": AT, "by": "human:lindenmann", "text": "forged elsewhere"})
    p.write_text(json.dumps(doc), encoding="utf-8")
    before = history.lines(root, doc)
    assert before[-1]["by"] == history.SYNC_BY and before[-2]["by"] == "human:lindenmann"
    (tmp_path / "drive").mkdir()
    safecopy.turn_on(root, tmp_path / "drive")
    safecopy.run(root, NOW)
    service.set_idle(empty, True)  # as `orch addon add sync` leaves it
    safecopy.restore(empty, tmp_path / "drive", safecopy.recovery_code(root))
    assert history.lines(empty, doc) == before
    repo.ensure(empty)  # sync turned on later adopts nothing
    history._ENABLED.clear()
    assert history.lines(empty, doc) == before


def test_the_copy_alone_never_makes_a_workspace_count_as_synced(work, empty, monkeypatch):
    """Else every line the person wrote would read "not verified here", here and after a restore."""
    from orch import history

    root, _, folder = work
    monkeypatch.setattr(orchcli, "is_active", lambda r: True)
    service.set_idle(root, True)
    assert cli.main(["--dir", str(root), "copy", "on", str(folder)]) == 0
    held = service.announce(root)
    assert loop.Loop(root, clock=lambda: NOW).run_forever(once=True) == "one pass done"
    service.forget(root, held)
    safecopy.restore(empty, folder, safecopy.recovery_code(root))
    history._ENABLED.clear()
    assert not history.sync_enabled(root) and not history.sync_enabled(empty)


def test_a_file_already_here_stays(work, empty):
    _, _, folder = work
    _, code = made(work)
    (empty / ".orch/chat").mkdir()
    (empty / ".orch/chat/2026-12-20.json").write_bytes(b"mine")
    assert safecopy.restore(empty, folder, code)["kept"] == ["chat/2026-12-20.json"]
    assert (empty / ".orch/chat/2026-12-20.json").read_bytes() == b"mine"


def test_the_next_day_adds_only_what_changed(work, monkeypatch):
    root, _, _folder = work
    target, _ = made(work)
    before = {p.name: p.stat().st_mtime_ns for p in (target / "parts").rglob("*") if p.is_file()}
    read = []
    real = safecopy._send
    monkeypatch.setattr(
        safecopy, "_send", lambda b, t, path, h: read.append(path.name) or real(b, t, path, h)
    )
    (root / ".orch/chat/2026-12-21.json").write_bytes(b"new day")
    safecopy.run(root, NOW + DAY)
    after = {p.name: p.stat().st_mtime_ns for p in (target / "parts").rglob("*") if p.is_file()}
    assert read == ["2026-12-21.json"]  # unchanged files are not even read
    assert len(after) == len(before) + 1 and before.items() <= after.items()


def test_a_part_that_is_gone_or_cut_off_is_sent_again(work, empty):
    root, files, folder = work
    target, code = made(work)
    parts = sorted(p for p in (target / "parts").rglob("*") if p.is_file())
    parts[0].unlink()
    parts[1].write_bytes(b"cut")
    with pytest.raises(repo.Refused, match="not here yet"):
        safecopy.restore(empty, folder, code)
    assert content(empty) == {}
    safecopy.run(root, NOW + DAY)
    safecopy.restore(empty, folder, code)
    assert content(empty) == files


def test_a_damaged_file_is_named_and_the_rest_comes_back(work, empty):
    _root, files, folder = work
    target, code = made(work)
    name = safecopy.Box(code).name(b"the offer")
    p = safecopy._part(target, name)
    p.write_bytes(p.read_bytes()[:-1] + bytes([p.read_bytes()[-1] ^ 1]))
    bad = f"tickets/{T}/artifacts/offer äöü & more.txt"
    assert safecopy.restore(empty, folder, code)["failed"] == [bad]
    assert content(empty) == {k: v for k, v in files.items() if k != bad}


def test_big_files_go_in_parts(work, empty, monkeypatch):
    _root, files, folder = work
    monkeypatch.setattr(safecopy, "PART", 1000)
    _, code = made(work)
    safecopy.restore(empty, folder, code)
    assert content(empty) == files


def test_14_days_stay_an_older_day_can_be_restored_and_unused_parts_go(work, empty):
    root, _files, folder = work
    target, code = made(work)
    chat = root / ".orch/chat/2026-12-20.json"
    for n in range(1, safecopy.KEEP + 3):
        chat.write_bytes(b"day %d" % n)
        safecopy.run(root, NOW + n * DAY)
    assert len(safecopy._days(target)) == safecopy.KEEP
    box = safecopy.Box(code)
    assert not safecopy._part(target, box.name(b"day 2")).exists()
    assert safecopy._part(target, box.name(b"day 3")).exists()
    day = safecopy._iso(NOW + 5 * DAY)[:10]
    safecopy.restore(empty, folder, code, day)
    assert (empty / ".orch/chat/2026-12-20.json").read_bytes() == b"day 5"


def test_a_path_that_leaves_the_tickets_is_never_written(work, empty, tmp_path):
    target, code = made(work)
    box = safecopy.Box(code)
    name = box.name(b"the offer")
    bad = [
        "../out.txt",
        "tickets/../../out.txt",
        "/etc/x",
        "secrets/relay.json",
        "config.toml",
        "tickets//x",
        "chat",
    ]
    doc = {
        "schema": safecopy.SCHEMA,
        "made_at": "2030-01-01T00:00:00Z",
        "files": [[b, 9, [name]] for b in bad],
    }
    day = "2030-01-01T000000Z.orchcopy"
    (target / "days" / day).write_bytes(box.lock(safecopy.zlib.compress(json.dumps(doc).encode()), day))
    assert safecopy.restore(empty, target, code)["failed"] == bad
    assert not (tmp_path / "out.txt").exists() and content(empty) == {}


@pytest.mark.skipif(os.name == "nt", reason="links need rights on Windows")
def test_a_link_is_left_out_not_followed(work):
    root, _, _ = work
    os.symlink(root / ".orch/secrets/relay.json", root / f".orch/tickets/{T}/artifacts/link.txt")
    os.symlink(root / ".orch/secrets", root / ".orch/chat/folder")
    target, code = made(work)
    doc = safecopy._open_day(safecopy.Box(code), safecopy._days(target)[-1])
    assert not [f for f in doc["files"] if "link" in f[0] or "folder" in f[0]]


def test_the_folder_must_exist_and_lie_outside_the_workspace(work, tmp_path):
    root, _, _folder = work
    (root / "inside").mkdir()
    for bad, why in (
        (root / "inside", "outside"),
        (tmp_path / "nowhere", "does not exist"),
        ("relative", "whole path"),
    ):
        with pytest.raises(repo.Refused, match=why):
            safecopy.turn_on(root, bad)
    assert not safecopy.is_on(root)


def test_a_missing_disk_is_a_problem_that_is_told_and_tried_again(work):
    root, _, _folder = work
    target, _ = made(work)
    target.rename(target.with_name("elsewhere"))
    later = NOW + DAY + 1
    assert safecopy.due(root, later)
    with pytest.raises(repo.Refused, match="not there"):
        safecopy.run(root, later)
    s = safecopy.status(root)
    assert "not there" in s["last_error"] and s["last_ok"] == safecopy._iso(NOW)
    assert not target.exists()  # never a second, empty copy where the disk was
    assert not safecopy.due(root, later + 60) and safecopy.due(root, later + safecopy.RETRY)


def test_the_same_code_after_off_and_on_and_a_damaged_key_is_never_replaced(work):
    root, _, folder = work
    target, code = made(work)
    safecopy.turn_off(root)
    assert not safecopy.due(root, NOW + 9 * DAY) and target.is_dir()
    safecopy.turn_on(root, folder)
    assert safecopy.recovery_code(root) == code and list(folder.iterdir()) == [target]
    key = root / ".orch/secrets" / safecopy.KEY
    key.write_text("{")
    with pytest.raises(repo.Refused, match="can't be read"):
        safecopy.turn_on(root, folder)
    assert key.read_text() == "{"


def test_the_background_loop_makes_the_copy_with_sync_itself_off(work, monkeypatch):
    root, _, folder = work
    monkeypatch.setattr(orchcli, "is_active", lambda r: True)
    monkeypatch.setattr(step, "run_once", lambda *a, **k: pytest.fail("sync itself is off"))
    lp = loop.Loop(root, clock=lambda: NOW)
    assert lp.ended()  # nothing is on
    safecopy.turn_on(root, folder)
    assert lp.run_forever(once=True) == "one pass done"
    assert safecopy.status(root)["last_ok"] == safecopy._iso(NOW)
    safecopy.turn_off(root)
    assert lp.ended()


def test_a_failing_copy_never_holds_up_sync(work, monkeypatch):
    root, _, folder = work
    monkeypatch.setattr(orchcli, "is_active", lambda r: True)
    monkeypatch.setattr(step, "run_once", lambda *a, **k: {"last_error": None})
    safecopy.turn_on(root, folder)
    (root / ".orch/run/sync/settings.json").write_text('{"mode": "local"}')
    monkeypatch.setattr(safecopy, "_copy", lambda *a: 1 / 0)
    loop.Loop(root, clock=lambda: NOW).run_forever(once=True)
    assert service.read(root, loop.INFO)["last_error"] is None
    assert "ZeroDivisionError" in safecopy.status(root)["last_error"]


def test_a_stop_request_ends_a_long_copy(work):
    root, _, folder = work
    safecopy.turn_on(root, folder)
    with pytest.raises(safecopy.Stopped):
        safecopy.run(root, NOW, stop=lambda: True)
    assert safecopy.due(root, NOW + 1)


def test_needs_tells_an_unseen_code_and_a_late_copy(work):
    root, _, folder = work
    safecopy.turn_on(root, folder)
    assert [r["id"] for r in needs.rows(root)] == ["sync:copy:code"]
    safecopy.recovery_code(root)
    assert needs.rows(root) == []
    safecopy._save(root, safecopy.SETTINGS, {"folder": str(folder), "since": "2026-01-01T00:00:00Z"})
    assert [r["id"] for r in needs.rows(root)] == ["sync:copy:late"]


def test_the_commands(work, empty, capsys, monkeypatch):
    root, files, folder = work

    def run(where, *args):
        rc = cli.main(["--dir", str(where), "copy", *args])
        got = capsys.readouterr()
        return rc, got.out + got.err

    assert "off" in run(root, "status")[1]
    rc, text = run(root, "on", str(folder))
    assert rc == 0 and "orch sync copy now" in text and "orch sync copy code" in text
    code = json.loads((root / ".orch/secrets" / safecopy.KEY).read_text())["code"]
    assert code not in text
    assert run(root, "now")[0] == 0
    rc, text = run(root, "code")  # the output is caught: not a terminal
    assert rc == 2 and code not in text
    assert "Encrypted copy: on" in (cli.main(["--dir", str(root), "status"]), capsys.readouterr().out)[1]
    monkeypatch.setattr("sys.stdin", io.StringIO(code + "\n"))
    rc, text = run(empty, "restore", str(folder))
    assert rc == 0 and "Restored 1 tickets" in text
    assert content(empty) == files
    assert run(root, "off")[0] == 0 and not safecopy.is_on(root)


def test_the_format_stays_readable():
    """contracts/crypto.md §5: a copy made today must open with every later orch."""
    box = safecopy.Box("AAAA-BBBB-CCCC-DDDD-EEEE-FFFF-GGGG-2345")
    import hashlib
    import hmac

    raw = safecopy.base64.b32decode("AAAABBBBCCCCDDDDEEEEFFFFGGGG2345")
    prk = hmac.new(b"\0" * 32, raw, hashlib.sha256).digest()  # HKDF written out (RFC 5869)
    one = hmac.new(prk, b"orch-sync-copy-v1\x01", hashlib.sha256).digest()
    two = hmac.new(prk, one + b"orch-sync-copy-v1\x02", hashlib.sha256).digest()
    assert box.name(b"x") == hmac.new(two, b"x", hashlib.sha256).hexdigest()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    blob = b"OSC1" + b"n" * 12 + AESGCM(one).encrypt(b"n" * 12, b"plain", b"OSC1" + b"name")
    assert box.open(blob, "name") == b"plain" and box.open(blob, "other") is None


def test_a_new_computers_starter_task_makes_way(work, empty):
    """`orch init` on a new computer adds its own starter task: that workspace still counts as empty."""
    from orch import init, tickets

    _, files, folder = work
    _, code = made(work)
    starter = init.starter(empty, "human:tester")
    r = safecopy.restore(empty, folder, code)
    assert r["starter_removed"] and content(empty) == files
    assert not tickets.ticket_path(empty, starter["id"]).exists()
    assert not (empty / ".orch/tickets" / starter["id"]).exists()


@pytest.mark.parametrize("touch", ["a line", "a done task", "a file", "a second ticket"])
def test_a_starter_task_someone_used_stays(work, empty, touch):
    from orch import init, tickets

    _, _, folder = work
    _, code = made(work)
    tid = init.starter(empty, "human:tester")["id"]
    if touch == "a line":
        tickets.log(empty, tid, "my own words", "human:tester")
    elif touch == "a done task":
        tickets.check_done(empty, tid, "c1", ['{"type": "note", "ref": "done"}'], "agent:claude")
    elif touch == "a file":
        (empty / ".orch/tickets" / tid / "artifacts").mkdir(parents=True, exist_ok=True)
        (empty / ".orch/tickets" / tid / "artifacts/mine.txt").write_text("mine")
    else:
        tickets.create(empty, "Mine", "human:tester")
    before = content(empty)
    with pytest.raises(repo.Refused, match="--no-starter"):
        safecopy.restore(empty, folder, code)
    assert content(empty) == before


def test_a_failed_restore_keeps_the_starter_task(work, empty):
    from orch import init, tickets

    _, _, folder = work
    made(work)
    tid = init.starter(empty, "human:tester")["id"]
    with pytest.raises(repo.Refused, match="does not fit"):
        safecopy.restore(empty, folder, "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")
    assert tickets.ticket_path(empty, tid).exists()


@pytest.mark.parametrize("synced", [False, True])
def test_restore_says_what_to_set_again(work, empty, capsys, monkeypatch, synced):
    root, _, folder = work
    if synced:
        (root / ".orch/.git").mkdir()
    _, code = made(work)
    (empty / ".orch/config.toml").write_text('[workspace]\ncode = "NEW"\n', encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO(code + "\n"))
    assert cli.main(["--dir", str(empty), "copy", "restore", str(folder)]) == 0
    text = capsys.readouterr().out
    assert "Set again on this computer" in text and "settings" in text and "logins and keys" in text
    assert "orch config set workspace.code ABC" in text
    assert "new recovery code" in text
    assert ("not verified here" in text) is synced


def test_only_a_real_ticket_code_reaches_the_printed_command(empty):
    folder = empty / ".orch/tickets"
    folder.mkdir()
    rels = []
    for n, key in enumerate(["ABC-1", "X; rm -rf ~-2", "X; rm -rf ~-3", "$(id)-4"]):
        (folder / f"t_aaaaa{n}.json").write_text(json.dumps({"key": key}), encoding="utf-8")
        rels.append(f"tickets/t_aaaaa{n}.json")
    (folder / "t_bbbbbb.json").write_text("[]", encoding="utf-8")
    assert safecopy._old_code(empty, [*rels, "tickets/t_bbbbbb.json"]) == "ABC"
