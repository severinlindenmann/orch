import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from orch_sync import cli, incoming, paths, repo, step

# clock-relative (a fixed day expires: sync's 24 h future check would pause everything): 12:00 of the old fixed
# day is "the start of this hour", the other times keep their distance from it.
BASE = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)


def at(hour, minute=0):
    return (BASE + timedelta(hours=hour - 12, minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = at(12)
TICKET = "tickets/t_abc123.json"
ART = "tickets/t_abc123/artifacts/a.txt"


def ticket(**extra):
    return dict(
        schema="orch.ticket/1",
        id="t_abc123",
        title="A task",
        status="open",
        created_at=NOW,
        updated_at=NOW,
        checklist=[],
        refs=[],
        questions=[],
        history=[],
        **extra,
    )


def save(root, path=TICKET, value=None):
    p = root / ".orch" / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(value if isinstance(value, bytes) else json.dumps(value or ticket()).encode())
    return p


def set_remote(root, remote, *args):
    """`orch sync set --mode remote --remote <remote>` (choosing the address)."""
    return cli.main(["--dir", str(root), "set", "--mode", "remote", "--remote", str(remote), *args])


def configure(root, remote=None):
    if remote:
        assert set_remote(root, remote) == 0
        return
    assert cli.main(["--dir", str(root), "set", "--mode", "local"]) == 0


def run(root):
    return step.run_once(root, "test", now=NOW)


def success(root):
    state = run(root)
    assert state["last_error"] is None, state
    return state


def tracked(root):
    return set(repo.git(root, "ls-tree", "-r", "--name-only", "HEAD").stdout.decode().splitlines())


def test_local_allowlist(root):
    configure(root)
    save(root)
    for path in ("me/x", "secrets/orp_local", "run/x", "tickets/t_abc123/artifacts/.env.local"):
        save(root, path, b"private")
    save(root, ART, b"x" * 26_000_000)
    save(root, "tickets/t_general.json", dict(ticket(), id="t_general", general=True))
    state = success(root)
    assert tracked(root) == {TICKET}
    assert state["skipped"] == [
        f"tickets/t_abc123/artifacts/.env.local: {paths.KEPT_NAME}",  # stays here, and says so (ORCH-6557)
        f"{ART}: File exceeds 25 MB",
    ]
    assert state["last_ok"] == NOW


def test_local_only_items_are_quiet(root):
    configure(root)
    save(root, value=ticket(general=True))
    save(root, ART, b"private chat")
    for path in ("me/x", "secrets/x", "tickets/t_abc123/evidence/x", "tickets/t_second/artifacts/.env.local"):
        save(root, path, b"private")
    for _ in range(2):
        state = success(root)
        assert state["skipped"] == []
        assert state["notices"] == []
        assert tracked(root) == set()


@pytest.mark.parametrize("path", [ART, TICKET])
@pytest.mark.parametrize("secret", ["orp_" + "a" * 30, "-----BEGIN PRIVATE KEY-----"])
def test_secret_blocks_commit(root, path, secret):
    configure(root)
    save(root)
    value = dict(ticket(), note=secret) if path == TICKET else secret.encode()
    save(root, path, value)
    state = run(root)
    assert "secret" in state["last_error"]
    assert step.oid(root, "HEAD") is None
    assert not repo.git(root, "ls-files").stdout


@pytest.mark.parametrize("data", [b"PK\x03\x04archive", b"\x00\xffuncheckable"])
def test_cannot_check_blocks(root, data):
    configure(root)
    save(root)
    save(root, ART, data)
    assert "cannot-check" in run(root)["last_error"]
    assert step.oid(root, "HEAD") is None


def test_a_file_sync_cannot_look_into_is_kept_before_the_first_sync(root):
    """ORCH-3079: a workspace whose first sync meets a presentation (a zip) waits for the person's "keep my
    file". With nothing synced yet there is no HEAD, and that answer was refused ("Sync could not update its
    copy of the files"), so the first sync never happened."""
    from orch_sync import pause

    configure(root)
    save(root)
    save(root, ART, b"PK\x03\x04archive")
    assert run(root)["paused"]["files"] == [ART] and step.oid(root, "HEAD") is None
    state = pause.resolve(root, ART, "mine")
    assert state["paused"] is None and state["last_error"] is None
    assert tracked(root) == {TICKET, ART}
    assert success(root)["paused"] is None  # these bytes stay allowed: the next sync does not ask again


def test_missing_ticket_restored(root):
    configure(root)
    p = save(root)
    success(root)
    original = p.read_bytes()
    p.unlink()
    state = success(root)
    assert state["skipped"] == []
    assert state["notices"] == [f"Restored a missing ticket file: {TICKET}"]
    assert p.read_bytes() == original
    assert tracked(root) == {TICKET}
    assert success(root)["notices"] == []
    assert tracked(root) == {TICKET}


def test_artifact_deletion_threshold(root):
    configure(root)
    save(root)
    files = [f"tickets/t_abc123/artifacts/{n}.txt" for n in range(7)]
    for path in files:
        save(root, path, b"hello")
    success(root)
    head = step.oid(root, "HEAD")
    for path in files[:6]:
        (root / ".orch" / path).unlink()
    assert sorted(run(root)["paused"]["files"]) == files[:6]
    assert set(files) <= tracked(root)
    assert step.oid(root, "HEAD") == head
    from orch_sync.pause import resolve

    assert sorted(resolve(root, files[0], "mine", now=NOW)["paused"]["files"]) == files[1:6]
    assert (root / ".orch" / files[0]).read_bytes() == b"hello"


def test_removing_one_of_a_few_files_syncs_without_a_pause(root):
    # ORCH-3836: 1 of 4 files was "more than a fifth" and paused Backup
    configure(root)
    save(root)
    files = [f"tickets/t_abc123/artifacts/{n}.txt" for n in range(4)]
    for path in files:
        save(root, path, b"hello")
    success(root)
    (root / ".orch" / files[0]).unlink()
    assert not success(root).get("paused")
    assert files[0] not in tracked(root) and set(files[1:]) <= tracked(root)


def test_delete_them_removes_the_files_and_ends_the_pause(root):
    # ORCH-3836: the only choices put the files back; Delete them is the way out, bound to the synced copy
    from orch_sync import needs, pause

    configure(root)
    save(root)
    files = [f"tickets/t_abc123/artifacts/{n}.txt" for n in range(8)]
    for path in files:
        save(root, path, b"hello")
    success(root)
    for path in files[:6]:
        (root / ".orch" / path).unlink()
    assert sorted(run(root)["paused"]["files"]) == files[:6]
    row = next(r for r in needs.rows(root) if r["title"] == "0.txt")
    assert row["answer"]["options"] == ["Delete them", "Keep mine", "Keep theirs"]
    button = row["actions"][0]
    assert (button["label"], button["verb"], button["review"]["title"]) == (
        "Delete them",
        "delete-them",
        "Delete these 6 files?",
    )
    with pytest.raises(repo.Refused):
        pause.delete_them(root, files[7], now=NOW)  # only a file the pause lists
    result = pause.delete_them(root, files[0], now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert tracked(root) & set(files) == set(files[6:])
    assert not any((root / ".orch" / p).exists() for p in files[:6])
    assert not needs.rows(root)
    # used up: the records go once the files are gone, a later removal asks again
    assert not success(root).get("paused")
    assert cli.read(root, "delete-files") == {}


def test_delete_them_does_not_cover_a_file_that_changed(root):
    from orch_sync import pause

    configure(root)
    save(root)
    files = [f"tickets/t_abc123/artifacts/{n}.txt" for n in range(7)]
    for path in files:
        save(root, path, b"hello")
    success(root)
    for path in files[:6]:
        (root / ".orch" / path).unlink()
    head = step.entries(root, "HEAD")
    gone = {p: e for p, e in head.items() if p not in files[:6]}
    other = "0" * 40  # a record for another copy of the file (changed since, or planted) covers nothing
    store = {files[0]: {"kind": "delete-file", "target": f"{files[0]}:{other}", "id": "x", "blob": other}}
    step.write(root, "run/sync/delete-files.json", step.encoded(store))
    with pytest.raises(repo.Refused, match="Many files"):
        step.deletions(head, gone, allowed=pause.deletable(root))
    assert pause.deletable(root, prune=head) == frozenset() and cli.read(root, "delete-files") == {}
    # the record for exactly these copies lets them go
    store = {
        p: {"kind": "delete-file", "target": f"{p}:{head[p][1]}", "id": "x", "blob": head[p][1]}
        for p in files[:6]
    }
    step.write(root, "run/sync/delete-files.json", step.encoded(store))
    step.deletions(head, gone, allowed=pause.deletable(root))


def test_invalid_ticket_skipped(root):
    configure(root)
    save(root, value={"id": "t_abc123"})
    save(root, ART, b"ok")
    assert "problem" in str(success(root)["skipped"])
    assert tracked(root) == set()
    assert not repo.git(root, "ls-files").stdout


def test_stage_limits(root):
    configure(root)
    save(root, value=dict(ticket(), note="x" * 1_000_000))
    save(root, ART, b"private")
    assert "problem" in str(success(root)["skipped"])
    assert tracked(root) == set()


def test_cli_now_and_status(root, capsys):
    configure(root)
    save(root)
    assert cli.main(["--dir", str(root), "now", "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["--dir", str(root), "status", "--json"]) == 0
    state = json.loads(capsys.readouterr().out)
    assert state["last_ok"] and state["last_error"] is None and state["ahead"] == 1


def test_team_and_preview_checked_at_runtime(root):
    configure(root)
    settings = repo.safe(root, "run/sync/settings.json")
    settings.write_text(json.dumps({"mode": "remote", "kind": "team"}))
    assert "Team" in run(root)["last_error"]
    settings.write_text(json.dumps({"mode": "remote", "kind": "private"}))
    assert "preview" in run(root)["last_error"]


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_unsafe_local_file_skipped(root, kind):
    import os

    configure(root)
    save(root)
    target = save(root, "me/source", b"private bytes")
    p = root / ".orch" / ART
    p.parent.mkdir(parents=True)
    if kind == "symlink":
        p.symlink_to(target)
    elif kind == "hardlink":
        os.link(target, p)
    else:
        os.mkfifo(p)
    assert "local" in str(success(root)["skipped"]) or kind != "symlink"
    assert ART not in tracked(root)


def test_full_staged_bytes_rescanned(root):
    configure(root)
    save(root)
    save(root, ART, b"safe")
    success(root)
    save(root, ART, b"orp_" + b"x" * 30)
    repo.git(root, "add", "--", ART)
    repo.git(
        root, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-m", "unsafe base"
    )
    head = step.oid(root, "HEAD")
    save(root)
    assert "secret" in run(root)["last_error"]
    assert step.oid(root, "HEAD") == head
    assert not repo.git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv").stdout


def test_clock_is_commit_time(root):
    configure(root)
    save(root)
    success(root)
    result = repo.git(root, "show", "--no-ext-diff", "--no-textconv", "-s", "--format=%aI %cI", "HEAD")
    assert result.stdout.decode().strip().replace("+00:00", "Z") == f"{NOW} {NOW}"


def test_case_collision_and_folder_limit(root):
    configure(root)
    save(root, ART, b"one")
    save(root, "tickets/t_abc123/artifacts/A.TXT", b"two")
    # Case-sensitive filesystems retain both; on macOS assert the tree checker directly below.
    index = repo.local_dir(root) / "test-index"
    repo.git(root, "read-tree", "--empty", index=index)
    step.put(root, index, TICKET, step.encoded(ticket()))
    for path in (ART, "tickets/t_abc123/artifacts/A.TXT"):
        step.put(root, index, path, b"text")
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    with pytest.raises(repo.Refused, match="Case-fold"):
        step.validate_tree(root, tree)
    repo.git(root, "read-tree", "--empty", index=index)
    step.put(root, index, TICKET, step.encoded(ticket()))
    for n in range(201):
        step.put(root, index, f"tickets/t_abc123/artifacts/{n}.txt", b"text")
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    with pytest.raises(repo.Refused, match="Too much"):
        step.validate_tree(root, tree)


def test_step_lock_covers_state_write_and_recovers_scratch(root, monkeypatch):
    configure(root)
    save(root)
    abandoned = repo.safe(root, "run/tmp-sync/old-step/index")
    abandoned.parent.mkdir(parents=True)
    abandoned.write_bytes(b"leftover index")
    write = step.write

    def checked(root, relative, data):
        if relative == "run/sync/state.json":
            assert repo.safe(root, "run/sync/step.lock").exists()
            assert "already running" in run(root)["last_error"]
        write(root, relative, data)

    monkeypatch.setattr(step, "write", checked)
    success(root)
    assert not abandoned.exists()
    assert not repo.safe(root, "run/sync/step.lock").exists()


@pytest.mark.parametrize(
    "owner", [None, b'{"general": true,', step.encoded(ticket(general=True)), b'{"id":"t_abc123"}']
)
def test_tree_refuses_artifact_without_valid_owner(root, owner):
    configure(root)
    index = repo.local_dir(root) / "test-index"
    repo.git(root, "read-tree", "--empty", index=index)
    step.put(root, index, ART, b"private chat")
    if owner is not None:
        step.put(root, index, TICKET, owner)
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    with pytest.raises(ValueError):
        step.validate_tree(root, tree)


@pytest.mark.parametrize("value", [ticket(general=True, unknownfield="x"), ticket(general=True)])
def test_general_ticket_preserves_existing_folder(root, value):
    configure(root)
    save(root)
    for n in range(7):
        save(root, f"tickets/t_abc123/artifacts/{n}.txt", b"local")
    success(root)
    before = step.entries(root, "HEAD")
    save(root, value=value)
    assert success(root)["skipped"] == []
    assert step.entries(root, "HEAD") == before
    assert set(repo.git(root, "ls-files").stdout.decode().splitlines()) == set(before)
    assert (root / ".orch/tickets/t_abc123/artifacts/0.txt").read_bytes() == b"local"


def test_an_incoming_removal_that_empties_a_ticket_asks():
    old = {f"tickets/t_abc123/artifacts/{n}.txt": None for n in range(3)}
    assert incoming.many_removed(list(old), old, incoming=True)
    assert not incoming.many_removed(list(old), old)  # removed on this computer: the person did it


@pytest.mark.parametrize(
    ("count", "removed", "blocked"),
    [(5, 2, False), (6, 2, False), (9, 2, False), (10, 3, True), (30, 6, True), (6, 1, False)],
)
def test_deletion_limits_per_ticket(count, removed, blocked):
    old = {f"tickets/t_abc123/artifacts/{n}.txt": None for n in range(count)}
    # Other tickets must not dilute the percentage for this ticket.
    old.update({f"tickets/t_second/artifacts/{n}.txt": None for n in range(100)})
    new = {
        p: e
        for p, e in old.items()
        if p not in {f"tickets/t_abc123/artifacts/{n}.txt" for n in range(removed)}
    }
    if blocked:
        with pytest.raises(repo.Refused, match="Many files"):
            step.deletions(old, new)
    else:
        step.deletions(old, new)


def test_unreadable_tracked_ticket_preserves_folder(root, monkeypatch):
    from pathlib import Path

    configure(root)
    save(root)
    save(root, ART, b"private chat")
    success(root)
    before = step.entries(root, "HEAD")
    save(root, ART, b"changed locally")
    read_bytes = Path.read_bytes

    def unreadable(path):
        if path == root / ".orch" / TICKET:
            raise PermissionError("Ticket cannot be read")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", unreadable)
    assert "cannot be read" in str(success(root)["skipped"])
    assert step.entries(root, "HEAD") == before
    assert set(repo.git(root, "ls-files").stdout.decode().splitlines()) == {TICKET, ART}


def test_future_dated_remote_ticket_does_not_win(root):
    # Fable A15: updated_at 9999-... won every both-changed field, permanently.
    from orch_sync import pause

    base = ticket()
    local = dict(ticket(), title="Local title", updated_at=at(12, 30))
    remote = dict(ticket(), title="Remote title", updated_at="9999-12-31T23:59:59Z")
    with pytest.raises(pause.Pause, match="future"):
        step.merge_document(root, TICKET, base, local, remote, NOW)
    near = dict(remote, updated_at=at(12, 40))  # small clock skew is normal
    assert step.merge_document(root, TICKET, base, local, near, NOW)["title"] == "Remote title"


def test_failed_write_leaves_no_temp_file(root, monkeypatch):
    # Fable A12: a temp file named like an artifact survived a failed write and was synced.
    import os

    configure(root)
    save(root)
    p = save(root, ART, b"old")
    os.chmod(p, 0o640)
    step.write(root, ART, b"new")
    assert p.read_bytes() == b"new" and (p.stat().st_mode & 0o777) == 0o640
    monkeypatch.setattr(step.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        step.write(root, ART, b"partial")
    assert sorted(x.name for x in p.parent.iterdir()) == ["a.txt"]
    assert p.read_bytes() == b"new"


def test_merge_document_keeps_both_history_lines(root):
    local_line = {"at": NOW, "by": "human:lindenmann", "text": "Answered q1: yes"}
    remote_line = {"at": NOW, "by": "agent:relay from ph_abc", "text": "Approved"}
    local = dict(ticket(), history=[local_line])
    remote = dict(ticket(), history=[remote_line])
    out = step.merge_document(root, TICKET, ticket(), local, remote, NOW)
    assert local_line in out["history"]
    assert remote_line in out["history"]


def test_a_ticket_with_an_orch_history_line_is_synced():
    """orch writes system notes ("The agent stopped ...") with by: "orch"; sync must not skip such a ticket."""
    note = {"at": NOW, "by": "orch", "text": "The agent stopped before the work was finished."}
    doc = step.document(TICKET, json.dumps({**ticket(), "history": [note]}).encode())
    assert doc["history"][0]["by"] == "orch"


def test_other_authors_still_fail_the_ticket_schema():
    for bad in ("Orch", "system", "someone", "orch:x"):
        note = {"at": NOW, "by": bad, "text": "x"}
        with pytest.raises(Exception, match="Ticket has a problem"):
            step.document(TICKET, json.dumps({**ticket(), "history": [note]}).encode())


def _windows_locale(monkeypatch):
    """Read text like Windows without UTF-8 mode: a read with no encoding uses cp1252 (ORCH-3832)."""
    from pathlib import Path

    real = Path.read_text

    def read_text(self, encoding=None, errors=None, **kw):
        return real(self, encoding=encoding or "cp1252", errors=errors, **kw)

    monkeypatch.setattr(Path, "read_text", read_text)


def test_a_state_with_an_accented_name_is_read_as_utf8_on_windows(root, monkeypatch):
    """ORCH-3832: 'Í' is C3 8D in UTF-8 and 0x8D is undefined in cp1252: a locale read bricked every later pass."""
    configure(root)
    save(root)
    assert run(root)["last_error"] is None
    p = root / ".orch/run/sync/state.json"
    state = json.loads(p.read_text(encoding="utf-8"))
    state["skipped"] = ["tickets/t_abc123/artifacts/Índice.pdf: the name has characters sync can't send"]
    p.write_bytes(step.encoded(state))
    assert b"\xc3\x8d" in p.read_bytes()
    _windows_locale(monkeypatch)
    assert cli.read(root, "state")["skipped"] == state["skipped"]
    assert cli.main(["--dir", str(root), "status"]) == 0
    again = run(root)
    assert again["last_error"] is None
    assert again["notices"] == []  # read as it is, not started again


@pytest.mark.parametrize("junk", [b"\xff\xfe not json", b"{broken", b"[]"])
def test_an_unreadable_state_file_heals_on_the_next_pass(root, junk):
    configure(root)
    save(root)
    assert run(root)["last_error"] is None
    p = root / ".orch/run/sync/state.json"
    p.write_bytes(junk)
    state = run(root)
    assert state["last_error"] is None
    assert any("could not be read" in n for n in state["notices"])
    assert json.loads(p.read_text(encoding="utf-8"))["last_error"] is None
    assert run(root)["notices"] == []


def _git_calls(root, monkeypatch):
    calls = []
    real = repo.git

    def counting(*args, **kw):
        calls.append(args[1] if len(args) > 1 else "?")
        return real(*args, **kw)

    monkeypatch.setattr(repo, "git", counting)
    return calls


def _many(root, per_ticket):
    for t in range(3):
        tid = f"t_many{t:02d}"
        save(root, f"tickets/{tid}.json", ticket() | {"id": tid})
        for i in range(per_ticket):
            save(root, f"tickets/{tid}/artifacts/f{i}.txt", f"file {i}".encode())


def test_a_pass_runs_as_many_git_calls_for_many_files_as_for_few(tmp_path, monkeypatch):
    counts = []
    for per_ticket in (2, 60):
        root = tmp_path / f"w{per_ticket}"
        (root / ".orch").mkdir(parents=True)
        configure(root)
        _many(root, per_ticket)
        success(root)
        save(root, "tickets/t_many00/artifacts/f1.txt", b"changed")
        with monkeypatch.context() as m:
            calls = _git_calls(root, m)
            success(root)
        counts.append(len(calls))
        assert "add" not in calls  # one update-index for all paths, not one git add per file
        assert repo.safe(root, step.STAT_CACHE).is_file()
    assert counts[1] <= counts[0] + 5, counts  # 180 files cost no more git processes than 6


def test_the_stat_cache_never_hides_a_change_of_the_same_size(root):
    configure(root)
    save(root)
    p = save(root, ART, b"aaaa")
    success(root)
    info = p.stat()
    p.write_bytes(b"bbbb")
    os.utime(p, ns=(info.st_atime_ns, info.st_mtime_ns))  # same size, same time: only the bytes differ
    success(root)
    assert repo.git(root, "show", f"HEAD:{ART}").stdout == b"bbbb"


def test_a_secret_in_a_blob_scanned_clean_elsewhere_is_still_found(root):
    configure(root)
    save(root)
    save(root, ART, b"plain words")
    success(root)
    save(root, ART, b"token ghp_" + b"a" * 36)
    assert run(root)["last_error"]
    assert "ghp_" not in repo.git(root, "show", f"HEAD:{ART}").stdout.decode()


def test_a_file_from_this_mac_stays_on_this_computer(root):
    """Security review ORCH-4659 L1 (mac.md §2.1): sync never pushes a file from This Mac."""
    from orch import macheld

    configure(root)
    save(root)
    mac = "tickets/t_abc123/artifacts/mac-screenshot-1.png"
    save(root, mac, b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)
    save(root, ART, b"plain")
    macheld.add(root, b"\x89PNG\r\n\x1a\n" + b"\x00" * 40, "mac-screenshot-1.png")
    state = success(root)
    assert tracked(root) == {TICKET, ART}
    assert state["skipped"] == [f"{mac}: {step.MAC_HELD}"]
    (root / ".orch" / "local" / "mac-held.json").write_text("{broken", encoding="utf-8")
    save(root, "tickets/t_abc123/artifacts/b.txt", b"new")
    state = success(root)  # the list cannot be read: no new ticket file goes out
    assert tracked(root) == {TICKET, ART}
    assert macheld.UNREADABLE_TEXT in state["skipped"]
