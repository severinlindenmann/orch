"""ORCH-6557: a ticket's file is saved whatever letters its name has, and comes back with the same name on macOS,
Windows and Linux; what cannot be saved is named, never left out silently."""

import json
import os
import subprocess
import unicodedata

import pytest
from test_safecopy import NOW as COPY_NOW
from test_safecopy import T, empty, work  # noqa: F401 - fixtures, used by name below
from test_step import TICKET, configure, run, save, success, ticket
from test_two_machines import both, machines  # noqa: F401 - the two-machine fixture

from orch_sync import act, cli, incoming, needs, paths, pause, repo, safecopy, scan, stagecache, step, view

FOLDER = "tickets/t_abc123/artifacts"
NFC = "Grüße an Müller.txt"
NFD = unicodedata.normalize("NFD", "Übersicht März.txt")  # ü as two characters, as some Mac programs write it
NAMES = [
    NFC,
    NFD,
    "Q&A + 100% #1, it's [ok] {x} =; @home!.txt",
    "東京の予定.txt",
    "Отчёт.txt",
    "🎉 Fest 👨‍👩‍👧 ❤️.txt",
    "Fotos März/Bild ä 1.txt",
    "AC／DC： Live.txt",  # the wide forms a download puts in place of / and :
    "-ä.txt",
    "x" * 251 + ".txt",
    "ü" * 125 + ".txt",
]


def names(root, ref="HEAD"):
    return {p for p in step.entries(root, ref) if "/artifacts/" in p}


def at(root, folder=FOLDER):
    """The folder, also for names that make a path longer than Windows opens by itself."""
    return repo.wide(root / ".orch" / folder, always=True)


def put(root, *files, data=b"text"):
    for name in files:
        p = at(root) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def live(root):
    top = at(root)
    return {p.relative_to(top).as_posix() for p in top.rglob("*") if p.is_file()}


def two_spellings(root):
    """Does this disk keep `Plan` and `plan` as two files (Linux), or as one (macOS, Windows)?"""
    (root / "Probe").touch()
    return not (root / "probe").exists()


# ---- the plain copy


def test_every_name_goes_to_the_other_computer_and_back(machines):  # noqa: F811
    a, b, _ = machines
    save(a)
    put(a, *NAMES)
    state = success(a)
    assert state["skipped"] == []
    success(b)
    assert live(b) == set(NAMES)  # letter by letter: ü stays one or two characters, as it was written
    assert names(a) == names(b) == {f"{FOLDER}/{n}" for n in NAMES}
    put(b, NFC, NFD, data=b"changed on B")
    success(b)
    success(a)
    assert (at(a) / NFD).read_bytes() == b"changed on B"
    (at(a) / NFD).unlink()  # a removal finds its name in git too
    success(a)
    success(b)
    assert live(b) == set(NAMES) - {NFD}
    head = step.oid(a, "HEAD")
    success(a)
    assert step.oid(a, "HEAD") == head  # nothing new: no copy per pass


def test_files_left_out_before_the_update_are_saved_with_the_next_run(root, monkeypatch):
    configure(root)
    save(root)
    put(root, NFC)
    with monkeypatch.context() as old:
        old.setattr(paths, "allowed", lambda p: p.isascii())  # how it was
        assert success(root)["skipped"]
    assert names(root) == set()
    stagecache.forget(root)  # an update starts a new process
    assert success(root)["skipped"] == [] and names(root) == {f"{FOLDER}/{NFC}"}


REFUSED = [
    "../x",
    "a/../b",
    "./x",
    "a//b",
    "/x",
    "..",
    "a\\b",
    "a:b",
    "a*b",
    "a?b",
    'a"b',
    "a<b",
    "a>b",
    "a|b",
    "a\nb",
    "a\x00b",
    "a\x7fb",
    "a\u2028b",
    "a\u202eb",
    "a\u2066b",
    "a\ud800b",
    "a\uffffb",
    "ä.",
    "ä ",
    "ä./b",
    "．．",
    "．．／ä",
    "․․",
    ".\u200b.",
    "CON",
    "nul.ä",
    "COM¹.txt",
    "CONIN$",
    ".git",
    ".ＧＩＴ",
    ".g\u200cit",
    ".git/ä",
    "GIT~1",
    "gitmod~1",
    "gi7eba~1",
    ".gitmodules",
    ".gitattributes",
    "ä.pem",
    "ä.ＫＥＹ",
    ".e\u200bnv",
    "id_rsa ä",
    "ä.lock",
    ".tmp-ä",
    "~$Bericht.docx",
    "ü" * 126 + ".txt",
    "x" * 256,
]


@pytest.mark.parametrize("name", REFUSED)
def test_the_checks_for_unsafe_names_stay_as_strict(name):
    assert not paths.allowed(f"{FOLDER}/{name}")


@pytest.mark.parametrize("name", NAMES)
def test_an_accepted_name_is_never_a_reason_to_pause(name):
    assert paths.allowed(f"{FOLDER}/{name}") and scan.scan_path(f"{FOLDER}/{name}") == []


def test_only_a_tickets_files_may_have_such_names():
    for path in ("tickets/t_äbc123.json", "ä.txt", "me/ä.txt", "tickets/t_abc123/evidence/ä.txt"):
        assert not paths.allowed(path)


def test_an_incoming_name_that_leads_out_is_refused(ready):
    index = ready / "index"
    for name in ("ä:b", "．．", ".g\u200cit"):
        blob = repo.git(ready, "hash-object", "-w", "--stdin", input=b"x").stdout.decode().strip()
        leaf = f"100644 blob {blob}\t{name}\0".encode()
        tree = leaf
        for part in ("artifacts", "t_abc123", "tickets"):
            oid = repo.git(ready, "mktree", "-z", input=tree).stdout.decode().strip()
            tree = f"040000 tree {oid}\t{part}\0".encode()
        oid = repo.git(ready, "mktree", "-z", input=tree).stdout.decode().strip()
        found = incoming.check(ready, step.commit(ready, oid, [], "2030-01-01T00:00:00Z"), base=None)
        assert "path" in {p.code for p in found.problems}, name
        with pytest.raises(repo.Refused):
            step.validate_tree(ready, oid)
    assert not index.exists()


def test_a_name_that_cannot_be_saved_is_named_with_its_reason(root, capsys):
    configure(root)
    save(root)
    long = "ü" * 126 + ".txt"  # a Mac keeps it, Linux has no room for it
    files = {"ä.pem": paths.KEPT_NAME, "yarn.lock": paths.KEPT_NAME}
    if os.name != "nt":
        files |= {"Plan: ä?.txt": paths.ODD_NAME}
    try:
        put(root, long)
        files[long] = paths.LONG_NAME
    except OSError:
        pass  # Linux itself refuses it
    put(root, "fine ä.txt", *files)
    put(root, "~$fine.docx", ".tmp-1")  # a program's own temp files: nothing to tell
    state = success(root)
    assert names(root) == {f"{FOLDER}/fine ä.txt"}
    assert set(state["skipped"]) == {f"{FOLDER}/{n}: {why}" for n, why in files.items()}
    settings = cli.DEFAULTS | cli.read(root, "settings")
    card = act.status(root, settings)
    assert {r["name"]: r["why"] for r in card["not_synced"]} == {
        n[:120]: act.WHY[why] for n, why in files.items()
    }
    listed = next(
        b for b in view.build(root, settings)["blocks"] if b.get("title", "").startswith("Not backed up")
    )
    assert len(listed["items"]) == len(files)
    capsys.readouterr()
    for command in ("status", "now"):
        assert cli.main(["--dir", str(root), command]) == 0
        said = capsys.readouterr().out
        assert "ä.pem" in said and "yarn.lock" in said and act.WHY[paths.KEPT_NAME] in said


def test_more_than_fifty_are_counted_not_dropped(root, capsys):
    configure(root)
    save(root)
    put(root, *(f"ä{i}.pem" for i in range(60)))
    assert len(success(root)["skipped"]) == 60
    settings = cli.DEFAULTS | cli.read(root, "settings")
    card = act.status(root, settings)
    assert len(card["not_synced"]) == 50 and card["not_synced_more"] == 10
    listed = next(
        b for b in view.build(root, settings)["blocks"] if b.get("title", "").startswith("Not backed up")
    )
    assert listed["title"].endswith("60") and listed["more"] == 10
    capsys.readouterr()
    cli.main(["--dir", str(root), "status"])
    assert "60 files" in capsys.readouterr().out


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such names")
def test_a_name_in_an_old_encoding_never_stops_the_backup(root):
    configure(root)
    save(root)
    put(root, "ä.txt")
    try:
        (root / ".orch" / FOLDER / os.fsdecode(b"Gr\xfc\xdfe.txt")).write_bytes(b"x")
    except OSError:
        pytest.skip("this disk takes no such name")
    state = success(root)
    assert names(root) == {f"{FOLDER}/ä.txt"} and len(state["skipped"]) == 1
    assert cli.read(root, "state")["skipped"] == state["skipped"]


def test_a_file_left_behind_by_a_ticket_never_stops_the_backup(root):
    configure(root)
    save(root)
    put(root, "ä.txt")
    save(root, "tickets/t_second/artifacts/übrig.txt", b"x")
    state = success(root)
    assert state["skipped"] == [f"tickets/t_second/artifacts/übrig.txt: {paths.NO_TICKET}"]
    assert names(root) == {f"{FOLDER}/ä.txt"}


# ---- two spellings of one name


def test_two_files_that_are_one_name_elsewhere_save_one_and_name_the_other(root):
    if not two_spellings(root):
        pytest.skip("this disk keeps one of them only")
    configure(root)
    save(root)
    nfd = unicodedata.normalize("NFD", "Müller.txt")
    put(root, "Plan.txt", "plan.txt", "Müller.txt", nfd, "Ä/1.txt", "ä/2.txt", "rest.txt")
    state = success(root)
    kept = names(root)
    assert len(kept) == 4 and f"{FOLDER}/rest.txt" in kept
    assert len(state["skipped"]) == 3 and all(s.endswith(paths.SAME_NAME) for s in state["skipped"])
    assert success(root)["skipped"] == state["skipped"] and names(root) == kept  # and it stays with that one
    gone = next(p for p in kept if p.lower().endswith("plan.txt"))
    (root / ".orch" / gone).unlink()  # the saved one goes: the other takes its place
    success(root)
    assert {p for p in names(root) if p.lower().endswith("plan.txt")} == {
        f"{FOLDER}/Plan.txt",
        f"{FOLDER}/plan.txt",
    } - {gone}


def test_another_spelling_of_the_same_file_goes_on_under_its_first_name(root):
    """macOS and Windows: one file, renamed in case only (or a folder an old Mac disk spells with two characters)."""
    if two_spellings(root):
        pytest.skip("two files on this disk")
    configure(root)
    save(root)
    put(root, "Plan ä.txt", "Bilder/1.txt")
    success(root)
    top = at(root)
    os.rename(top / "Plan ä.txt", top / "plan Ä.txt")
    os.rename(top / "Bilder", top / "bilder")
    put(root, "bilder/2 ä.txt")
    (top / "plan Ä.txt").write_bytes(b"new words")
    state = success(root)
    assert state["skipped"] == []
    assert names(root) == {f"{FOLDER}/{n}" for n in ("Plan ä.txt", "Bilder/1.txt", "Bilder/2 ä.txt")}
    assert step.blob(root, step.entries(root, "HEAD")[f"{FOLDER}/Plan ä.txt"]) == b"new words"


# ---- the questions about such a file


def test_a_question_about_such_a_file_can_be_answered(root, capsys):
    configure(root)
    save(root)
    name = "👨‍👩‍👧 Bericht ä.pdf"
    put(root, name, data=b"%PDF-1.7 x")
    assert success(root)["waiting"] == [f"{FOLDER}/{name}"]
    row = needs.rows(root)[0]
    include = next(a for a in row["actions"] if a["label"] == "Include it")
    target = include["args"]["target"] if "args" in include else include["target"]
    assert not any(act.hidden_char(c) for c in target)  # a page never sends a hidden character
    assert cli.main(["--dir", str(root), "act", "include", "--", target]) == 0
    assert names(root) == {f"{FOLDER}/{name}"}


def test_keep_theirs_keeps_mine_beside_it_with_a_name_every_disk_takes(machines):  # noqa: F811
    a, b, _ = both(machines)
    name = "ü" * 125 + ".txt"
    put(a, name, data=b"one")
    success(a)
    success(b)
    put(a, name, data=b"from A")
    put(b, name, data=b"from B")
    success(a)
    assert run(b)["paused"]
    pause.resolve(b, f"{FOLDER}/{name}", "theirs")
    got = {n: (at(b) / n).read_bytes() for n in live(b)}
    assert got[name] == b"from A" and sorted(got.values()) == [b"from A", b"from B"]
    assert all(paths.allowed(f"{FOLDER}/{n}") for n in got)


# ---- the encrypted copy


def made(root, folder):
    safecopy.turn_on(root, folder, COPY_NOW)
    safecopy.run(root, COPY_NOW)
    return safecopy.recovery_code(root)


def test_the_encrypted_copy_brings_every_name_back(work, empty):  # noqa: F811
    root, _, folder = work
    top = at(root, f"tickets/{T}/artifacts")
    for n, name in enumerate(NAMES):
        (top / name).parent.mkdir(parents=True, exist_ok=True)
        (top / name).write_bytes(str(n).encode())
    result = safecopy.restore(empty, folder, made(root, folder))
    assert result["failed"] == result["kept"] == []
    back = at(empty, f"tickets/{T}/artifacts")
    found = {p.relative_to(back).as_posix() for p in back.rglob("*") if p.is_file()}
    assert set(NAMES) <= found
    assert all((back / name).read_bytes() == str(n).encode() for n, name in enumerate(NAMES))


def test_the_encrypted_copy_names_what_it_leaves_out(work):  # noqa: F811
    root, _, folder = work
    (root / f".orch/tickets/{T}/artifacts/schlüssel ä.pem").write_bytes(b"x")
    made(root, folder)
    status = safecopy.status(root)
    assert len(status["left_out_names"]) == status["left_out"] == 3
    assert "schlüssel ä.pem" in cli.copy_line(status)


def test_the_encrypted_copy_saves_a_tickets_lock_and_tmp_files(work, empty):  # noqa: F811
    root, _, folder = work
    files = root / f".orch/tickets/{T}/artifacts"
    for name in ("yarn.lock", "Entwurf für März.tmp", ".lock-x", ".tmp-x"):
        (files / name).write_bytes(b"x")
    (root / ".orch/tickets/other.lock").write_bytes(b"orch's own")
    code = made(root, folder)
    assert not {"yarn.lock", "Entwurf für März.tmp"} & {*safecopy.status(root)["left_out_names"]}
    safecopy.restore(empty, folder, code)
    back = {p.name for p in (empty / ".orch/tickets").rglob("*") if p.is_file()}
    assert {"yarn.lock", "Entwurf für März.tmp"} <= back
    assert not {".lock-x", ".tmp-x", "other.lock"} & back


def test_a_temp_copy_of_a_key_is_not_in_the_encrypted_copy(work):  # noqa: F811
    root, _, folder = work
    files = root / f".orch/tickets/{T}/artifacts"
    for name in ("server.pem.tmp", "deploy.key.lock"):
        (files / name).write_bytes(b"x")
    made(root, folder)
    assert {"server.pem.tmp", "deploy.key.lock"} <= {*safecopy.status(root)["left_out_names"]}


def test_a_tmp_file_another_program_holds_does_not_stop_the_copy(work, monkeypatch):  # noqa: F811
    """On Windows an open file may refuse every reader: such a file was skipped before it was saved at all."""
    root, _, folder = work
    (root / f".orch/tickets/{T}/artifacts/held.tmp").write_bytes(b"x")
    real = os.open

    def held(path, *args, **kwargs):
        if str(path).endswith("held.tmp"):
            raise PermissionError(13, "in use", path)  # as os.open raises it: with what it was given
        return real(path, *args, **kwargs)

    monkeypatch.setattr(safecopy.os, "open", held)
    made(root, folder)
    assert "held.tmp" in safecopy.status(root)["left_out_names"]


def test_two_names_that_are_one_here_both_come_back(work, empty):  # noqa: F811
    """A copy from Linux holds Plan.txt and plan.txt; on a Mac or Windows the second gets a name of its own."""
    root, _, folder = work
    code = made(root, folder)
    target = next(folder.glob("orch-copy-*"))
    box, have = safecopy.Box(code), safecopy._have(target)
    files, want = [], {}
    for name in ("Plan ä.txt", "plan Ä.txt"):
        data = name.encode()
        part = box.name(data)
        safecopy._put(safecopy._part(target, part), box.lock(data, part))
        have[part] = len(data) + safecopy.OVERHEAD
        files.append([f"tickets/{T}/artifacts/{name}", len(data), [part]])
        want[name] = data
    day = "2030-01-01T000000Z.orchcopy"
    doc = {"schema": safecopy.SCHEMA, "made_at": "2030-01-01T00:00:00Z", "files": files}
    (target / "days" / day).write_bytes(box.lock(safecopy.zlib.compress(json.dumps(doc).encode()), day))
    result = safecopy.restore(empty, folder, code)
    assert result["failed"] == result["kept"] == []
    back = at(empty, f"tickets/{T}/artifacts")
    got = {p.name: p.read_bytes() for p in back.iterdir()}
    assert sorted(got.values()) == sorted(want.values())
    if two_spellings(empty):
        assert got == want and result["renamed"] == []
    else:
        assert result["renamed"] == [[f"tickets/{T}/artifacts/plan Ä.txt", "plan Ä (2).txt"]]


def test_git_reads_every_name_as_it_is(machines):  # noqa: F811
    """The remote holds the bytes of the name: git on a Mac would else write ü as one character."""
    a, _, bare = machines
    save(a, value=ticket())
    put(a, NFD)
    success(a)
    raw = subprocess.run(
        ["git", "--git-dir", str(bare), "ls-tree", "-r", "-z", "--name-only", "orch-state"],
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    assert f"{FOLDER}/{NFD}".encode() in raw and TICKET.encode() in raw
