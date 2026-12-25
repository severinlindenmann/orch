import contextlib
import json
import os
import re
import subprocess
import time

import pytest
from test_step import ART, NOW, TICKET, at, configure, run, save, set_remote, success, ticket, tracked

from orch_sync import pause, repo, step


class Crash(BaseException):  # a killed process: no `except Exception` in the step runs
    pass


ID = ("-c", "user.name=test", "-c", "user.email=test@example.invalid")  # machines have no git identity


@pytest.fixture
def machines(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], capture_output=True, check=True)
    roots = [tmp_path / name for name in ("A", "B")]
    for root in roots:
        (root / ".orch").mkdir(parents=True)
        configure(root, bare)
    return *roots, bare


def load(root):
    return json.loads((root / ".orch" / TICKET).read_text())


def edit(root, **values):
    save(root, value=load(root) | values)


def both(machines):
    a, b, bare = machines
    save(a)
    success(a)
    success(b)
    success(a)
    return a, b, bare


def remote_sha(bare):
    return subprocess.run(
        ["git", "--git-dir", str(bare), "rev-parse", "orch-state"], capture_output=True, check=True
    ).stdout.strip()


def test_hostile_local_remote_hooks_never_run(machines):
    # Fable B1: the shared remote is a local bare repository (test install). Once a peer plants executable
    # hooks in it, real sync rounds stop with the inspection's refusal (not "offline") before any git runs
    # inside it; no hook ever runs.
    a, b, bare = machines
    both(machines)
    canary = bare.parent / "PWNED"
    for name in ("pre-receive", "update", "post-receive", "post-update", "reference-transaction"):
        hook = bare / "hooks" / name
        hook.write_text(f'#!/bin/sh\necho {name} >> "{canary}"\n')
        hook.chmod(0o755)
    edit(b, title="from B", updated_at=at(13))
    before = remote_sha(bare)
    for root in (b, a):
        assert run(root)["last_error"] == repo.LOCAL_REMOTE_REFUSED
    assert remote_sha(bare) == before
    assert not canary.exists()


def test_hostile_local_remote_config_never_runs(machines):
    # A peer writes a command-bearing key into the shared local remote's own config (and an alternate, so the
    # command would run). The next round is refused before git runs inside it.
    a, b, bare = machines
    both(machines)
    canary = bare.parent / "PWNED"
    other = bare.parent / "other.git"
    subprocess.run(["git", "init", "--bare", str(other)], capture_output=True, check=True)
    (bare / "objects/info/alternates").write_text(f"{other / 'objects'}\n")
    subprocess.run(
        ["git", "--git-dir", str(bare), "config", "core.alternateRefsCommand", f'touch "{canary}"'],
        check=True,
    )
    for root in (a, b):
        assert run(root)["last_error"] == repo.LOCAL_REMOTE_REFUSED
    assert not canary.exists()


def test_two_fields_status_counter(machines):
    a, b, _ = both(machines)
    edit(a, title="A title", updated_at=at(13))
    edit(b, note="B note", updated_at=at(14))
    save(a, "ticket-counter.json", {"last": 10})
    save(b, "ticket-counter.json", {"last": 20})
    success(a)
    success(b)
    success(a)
    assert load(a)["title"] == "A title" and load(a)["note"] == "B note"
    assert json.loads((a / ".orch/ticket-counter.json").read_text())["last"] == 20
    edit(a, status="done", updated_at=at(15))
    edit(b, status="active", updated_at=at(16))
    success(a)
    success(b)
    success(a)
    assert load(a)["status"] == load(b)["status"] == "done"
    assert any(h["at"] == NOW and "status" in h["text"] for h in load(b)["history"])


def test_tracked_turned_general(machines):
    a, b, bare = both(machines)
    save(a, ART, b"original artifact")
    success(a)
    before = step.entries(a, "HEAD")
    edit(a, general=True)
    save(a, ART, b"local artifact change")
    chat = "tickets/t_abc123/artifacts/chat.txt"
    save(a, chat, b"private chat text")
    other = "tickets/t_second.json"
    save(a, other, ticket() | {"id": "t_second"})
    state = success(a)
    assert state["skipped"] == []
    assert load(a)["general"] is True
    for path in (TICKET, ART):
        assert step.entries(a, "HEAD")[path] == before[path]
        remote_blob = subprocess.run(
            ["git", "--git-dir", str(bare), "show", "orch-state:" + path], capture_output=True, check=True
        ).stdout
        assert remote_blob == step.blob(a, before[path])
    reachable = subprocess.run(
        ["git", "--git-dir", str(bare), "rev-list", "--objects", "orch-state"],
        capture_output=True,
        check=True,
    ).stdout
    assert chat.encode() not in reachable
    success(b)
    assert tracked(b) == {TICKET, ART, other}
    assert load(b).get("general") is not True
    assert (b / ".orch" / ART).read_bytes() == b"original artifact"


def test_offline_then_online(machines):
    a, b, bare = both(machines)
    moved = bare.with_name("offline.git")
    bare.rename(moved)
    edit(b, title="Offline edit")
    assert run(b)["last_error"] == "offline"
    assert b"Offline edit" in repo.git(b, "show", "HEAD:" + TICKET).stdout
    moved.rename(bare)
    success(b)
    success(a)
    assert load(a)["title"] == "Offline edit"


def hostile(a, bare, args):
    repo.git(a, "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args)
    repo.git(a, "push", "--force", "origin", "HEAD:orch-state")
    return remote_sha(bare)


def test_force_push_closed(machines):
    a, b, bare = both(machines)
    tree = step.oid(a, "HEAD^{tree}")
    # Use a different timestamp: an idle sync now retains the initial root commit.
    new = step.commit(a, tree, [], at(13))
    repo.git(a, "update-ref", "refs/heads/orch-state", new)
    repo.git(a, "push", "--force", "origin", "HEAD:orch-state")
    before, content, tip = step.oid(b, "HEAD"), load(b), remote_sha(bare)
    assert "rewritten" in run(b)["last_error"]
    assert step.oid(b, "HEAD") == before and load(b) == content and remote_sha(bare) == tip


@pytest.mark.parametrize("path", [TICKET, ART])
def test_incoming_deletion_closed(machines, path):
    a, b, bare = both(machines)
    extra = [f"tickets/t_abc123/artifacts/x{n}.txt" for n in range(5)] if path == ART else []
    if path == ART:
        save(a, ART, b"artifact")
        for name in extra:  # ORCH-3836: one file of a few is no "many"; six are
            save(a, name, b"more")
        success(a)
        success(b)
        success(a)
    repo.git(a, "rm", "--", path, *extra)
    tip = hostile(a, bare, ["commit", "-m", "delete"])
    head = step.oid(b, "HEAD")
    before = (b / ".orch" / path).read_bytes()
    assert run(b)["last_error"]
    assert step.oid(b, "HEAD") == head
    assert (b / ".orch" / path).read_bytes() == before and remote_sha(bare) == tip


def test_ext_held_sessions_local(machines):
    a, b, _ = both(machines)
    edit(b, ext={"automation": {"enabled": False}})
    success(b)
    success(a)
    # Inject a remote block even though this machine would hold it on receipt.
    edit(
        a,
        ext={"automation": {"enabled": True}},
        sessions=[{"agent": "codex", "host": "same-host", "id": "resume-me", "last_used": NOW}],
    )
    repo.git(a, "add", "--", TICKET)
    hostile(a, machines[2], ["commit", "-m", "incoming automation and session"])
    success(b)
    assert load(b)["ext"]["automation"] == {"enabled": False}
    assert not load(b).get("sessions")
    held = list((b / ".orch/run/sync/held").glob("*.json"))
    assert any(json.loads(p.read_text())["value"] == {"enabled": True} for p in held)


def test_artifact_conflict_closed(machines):
    a, b, bare = both(machines)
    save(a, ART, b"base\n")
    success(a)
    success(b)
    success(a)
    save(a, ART, b"A\n")
    save(b, ART, b"B\n")
    success(a)
    tip = remote_sha(bare)
    assert "Conflicting result" in run(b)["last_error"]
    assert (b / ".orch" / ART).read_bytes() == b"B\n"
    assert remote_sha(bare) == tip


def test_agent_write_between_commit_apply(machines, monkeypatch):
    a, b, bare = both(machines)
    save(a, ART, b"original")
    success(a)
    success(b)
    success(a)
    save(a, ART, b"remote edit")
    success(a)
    apply = step.apply

    def agent_write(root, old, new, state, merges=None):
        save(root, ART, b"agent edit")
        return apply(root, old, new, state, merges)

    monkeypatch.setattr(step, "apply", agent_write)
    tip = remote_sha(bare)
    assert "busy" in run(b)["last_error"]
    assert (b / ".orch" / ART).read_bytes() == b"agent edit"
    assert remote_sha(bare) == tip


def test_crash_before_apply_recovers(machines, monkeypatch):
    a, b, _ = both(machines)
    edit(a, title="After crash")
    success(a)

    def crash(*args):
        raise Crash("crash")

    with monkeypatch.context() as m:
        m.setattr(step, "apply", crash)
        with pytest.raises(Crash, match="crash"):
            run(b)
    assert (b / ".orch/run/sync/pending.json").exists()
    success(b)
    assert load(b)["title"] == "After crash"
    success(b)
    assert load(b)["title"] == "After crash"
    assert not (b / ".orch/run/sync/pending.json").exists()


def test_forged_pending_missing_merges_refuses_before_writes(machines, monkeypatch):
    a, b, bare = both(machines)
    edit(a, title="Forged recovery")
    save(a, "ticket-counter.json", {"last": 20})
    success(a)

    def crash(*args):
        raise Crash("crash")

    with monkeypatch.context() as m:
        m.setattr(step, "apply", crash)
        with pytest.raises(Crash, match="crash"):
            run(b)
    pending_path = b / ".orch/run/sync/pending.json"
    pending = json.loads(pending_path.read_text())
    assert TICKET in pending["merges"]
    pending["merges"] = {}
    pending_path.write_bytes(step.encoded(pending))
    before = {
        path: (b / ".orch" / path).read_bytes() if (b / ".orch" / path).exists() else None
        for path in (TICKET, "ticket-counter.json")
    }
    head, tip = step.oid(b, "HEAD"), remote_sha(bare)
    git, write = repo.git, step.write

    def checked_git(root, *args, **kwargs):
        assert args[0] not in ("update-ref", "push")
        return git(root, *args, **kwargs)

    def no_write(root, path, data):
        assert path == "run/sync/state.json"  # Recording the refusal is allowed.
        return write(root, path, data)

    monkeypatch.setattr(repo, "git", checked_git)
    monkeypatch.setattr(step, "write", no_write)
    assert "busy" in run(b)["last_error"]
    for path, data in before.items():
        p = b / ".orch" / path
        assert (p.read_bytes() if p.exists() else None) == data
    assert step.oid(b, "HEAD") == head and remote_sha(bare) == tip


def test_first_push_excludes_old_history(machines):
    a, _, bare = machines
    save(a, "me/old-secret", b"orp_" + b"x" * 30)
    repo.git(a, "add", "-f", "--", "me/old-secret")
    repo.git(
        a, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-m", "private history"
    )
    old = step.oid(a, "HEAD")
    save(a)
    success(a)
    reachable = subprocess.run(
        ["git", "--git-dir", str(bare), "rev-list", "--objects", "orch-state"],
        capture_output=True,
        check=True,
    ).stdout
    assert old.encode() not in reachable and b"old-secret" not in reachable
    assert repo.git(a, "cat-file", "-t", old).stdout == b"commit\n"


def test_synced_files_cannot_enable_remote(machines):
    a, b, bare = both(machines)
    before = (b / ".orch/run/sync/settings.json").read_bytes()
    save(a, "run/sync/settings.json", {"mode": "remote", "kind": "team", "remote": "/evil"})
    repo.git(a, "add", "-f", "--", "run/sync/settings.json")
    hostile(a, bare, ["commit", "-m", "settings injection"])
    assert run(b)["last_error"]
    assert (b / ".orch/run/sync/settings.json").read_bytes() == before


@pytest.mark.parametrize("payload", [b"orp_" + b"a" * 30, b"PK\x03\x04archive"])
def test_incoming_scan_blocks_before_commit(machines, payload):
    a, b, bare = both(machines)
    save(a, ART, payload)
    repo.git(a, "add", "--", ART)
    tip = hostile(a, bare, ["commit", "-m", "hostile bytes"])
    edit(b, title="Uncommitted local edit")
    head = step.oid(b, "HEAD")
    assert run(b)["last_error"]
    assert step.oid(b, "HEAD") == head
    assert load(b)["title"] == "Uncommitted local edit"
    assert not (b / ".orch" / ART).exists() and remote_sha(bare) == tip


def test_new_ticket_ext_and_session_held(machines):
    a, b, _ = machines
    from test_step import ticket

    save(
        a,
        value=ticket(
            ext={"scheduler": {"command": "never-run"}},
            sessions=[{"agent": "codex", "host": "localhost", "id": "remote", "last_used": NOW}],
        ),
    )
    success(a)
    success(b)
    assert not load(b).get("ext") and not load(b).get("sessions")
    assert list((b / ".orch/run/sync/held").glob("*.json"))


def test_non_ff_retries_once_from_fetch(machines, monkeypatch):
    a, b, _ = both(machines)
    edit(a, title="A concurrent edit")
    edit(b, note="B concurrent edit")
    git = repo.git
    pushes = []

    def racing_git(root, *args, **kwargs):
        if root == b and args[0] == "push":
            pushes.append(args)
            if len(pushes) == 1:
                success(a)
        return git(root, *args, **kwargs)

    monkeypatch.setattr(repo, "git", racing_git)
    success(b)
    assert len(pushes) == 2
    assert load(b)["title"] == "A concurrent edit" and load(b)["note"] == "B concurrent edit"


def test_remote_url_change_orphans_again(machines, tmp_path):
    a, _, _ = both(machines)
    edit(a, title="Give the old remote real history")
    success(a)
    old = step.oid(a, "HEAD")
    bare = tmp_path / "second.git"
    subprocess.run(["git", "init", "--bare", str(bare)], capture_output=True, check=True)
    configure(a, bare)
    success(a)
    parents = repo.git(a, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()
    assert len(parents) == 1 and parents[0] != old.encode()


def test_partial_apply_crash_is_idempotent(machines, monkeypatch):
    a, b, _ = both(machines)
    edit(a, title="New title")
    save(a, ART, b"new artifact")
    success(a)
    write = step.write
    replaced = []

    def crash_after_write(root, path, data):
        write(root, path, data)
        if path.startswith("tickets/"):
            replaced.append(path)
            raise Crash("crash after replace")

    with monkeypatch.context() as m:
        m.setattr(step, "write", crash_after_write)
        with pytest.raises(Crash):
            run(b)
    assert len(replaced) == 1
    success(b)
    assert load(b)["title"] == "New title" and (b / ".orch" / ART).read_bytes() == b"new artifact"


def test_live_key_clash_pauses_without_renumbering(machines):
    a, b, _ = both(machines)
    edit(a, key="AB1-1")
    edit(b, key="AB1-1")
    success(a)
    success(b)
    from test_step import ticket

    path = "tickets/t_second.json"
    save(b, path, dict(ticket(), id="t_second", key="AB1-1"))
    before = {p: repo.safe(b, p).read_bytes() for p in (TICKET, path)}
    assert run(b)["paused"]["key_clashes"]["AB1-1"]
    assert {p: repo.safe(b, p).read_bytes() for p in before} == before


def test_push_timeout_is_offline(machines, monkeypatch):
    a, _, _ = both(machines)
    edit(a, title="Pending push")
    git = repo.git

    def timeout(root, *args, **kwargs):
        if args[0] == "push":
            raise repo.Refused("Git operation failed")
        return git(root, *args, **kwargs)

    monkeypatch.setattr(repo, "git", timeout)
    assert run(a)["last_error"] == "offline"
    assert b"Pending push" in repo.git(a, "show", "HEAD:" + TICKET).stdout


@pytest.mark.parametrize("new_checked_commit", [False, True])
def test_merge_uses_checked_commit_when_remote_ref_moves(machines, monkeypatch, new_checked_commit):
    a, b, _ = both(machines)
    edit(a, title="Checked update")
    success(a)
    check, merged_tree = step.incoming.check, step.merged_tree
    checked, merged, moves = [], [], []

    def commit_once(root, tree, parent, message):
        # A commit no step ever builds itself (its own message and date), so it can never coincide with one.
        date = at(9)
        made = repo.git(
            root, *ID, "commit-tree", tree, "-p", parent, input=message.encode(), commit_date=date
        )
        return made.stdout.decode().strip()

    def racing_check(root, ref, **kwargs):
        # The ref moves at one exact point: right after the step's check of `ref` returned, before the step
        # uses the result. Nothing here depends on timing or on what else the step does.
        if new_checked_commit:
            # Also enforce the Result API: the returned commit is authoritative.
            ref = commit_once(root, step.oid(root, ref + "^{tree}"), ref, "checked copy\n")
        result = check(root, ref, **kwargs)
        assert not result.problems
        checked.append(result.commit)
        moved = commit_once(root, step.oid(root, result.commit + "^{tree}"), result.commit, "moved later\n")
        repo.git(root, "update-ref", "refs/remotes/origin/orch-state", moved)
        assert moved != result.commit and step.oid(root, "refs/remotes/origin/orch-state") == moved
        moves.append(moved)
        return result

    def checked_merge(root, head, remote, index, now, **kwargs):
        merged.append(remote)
        assert remote == checked[-1]
        return merged_tree(root, head, remote, index, now, **kwargs)

    monkeypatch.setattr(step.incoming, "check", racing_check)
    monkeypatch.setattr(step, "merged_tree", checked_merge)
    success(b)
    assert merged == checked and len(merged) == len(moves) == 1
    assert step.oid(b, "HEAD") == checked[0] and step.oid(b, "HEAD") not in moves  # never the moved ref
    assert load(b)["title"] == "Checked update"


@pytest.mark.parametrize("gate", ["environment", "helper"])
def test_remote_settings_require_preview_on_every_run(machines, monkeypatch, gate):
    a, _, bare = both(machines)
    settings = json.loads(repo.safe(a, "run/sync/settings.json").read_text())
    assert settings["mode"] == "remote"
    head, tip = step.oid(a, "HEAD"), remote_sha(bare)
    git, remote_allowed = repo.git, step.cli.remote_allowed
    calls, network = [], []
    if gate == "environment":
        monkeypatch.delenv("ORCH_SYNC_REMOTE_PREVIEW")

    def allowed():
        calls.append(True)
        return remote_allowed() if gate == "environment" else False

    def no_network(root, *args, **kwargs):
        if args[0] in ("fetch", "push"):
            network.append(args)
            pytest.fail("Remote operation without preview permission")
        return git(root, *args, **kwargs)

    monkeypatch.setattr(step.cli, "remote_allowed", allowed)
    monkeypatch.setattr(repo, "git", no_network)
    for _ in range(2):
        assert "preview" in run(a)["last_error"]
    assert len(calls) == 2 and not network
    assert step.oid(a, "HEAD") == head and remote_sha(bare) == tip


@pytest.mark.parametrize(
    "value",
    [
        b'{"general": true,',
        ticket(general=True, unknownfield="x"),
        ticket(general=True),
        ticket(general=True, note="x" * 1_100_000),
    ],
)
def test_general_artifacts_never_committed_or_pushed(machines, value):
    a, _, bare = machines
    save(a)
    if isinstance(value, dict):
        value = value | {"id": "t_genchat"}
    save(a, "tickets/t_genchat.json", value)
    artifact = "tickets/t_genchat/artifacts/chat.txt"
    save(a, artifact, b"private chat text")
    success(a)
    assert tracked(a) == {TICKET}
    reachable = subprocess.run(
        ["git", "--git-dir", str(bare), "rev-list", "--objects", "orch-state"],
        capture_output=True,
        check=True,
    ).stdout
    assert b"t_genchat" not in reachable
    assert artifact not in repo.git(a, "ls-files").stdout.decode()


@pytest.mark.parametrize(
    ("path", "payload", "remove"),
    [
        ("me/private.txt", b"orp_" + b"z" * 30, True),
        ("me/notes.txt", b"just private notes", False),
        (ART, b"prefix\n" + b"x" * 20_000 + b"\norp_" + b"z" * 30, True),
    ],
)
def test_outgoing_history_scanned_before_push(machines, monkeypatch, path, payload, remove):
    a, _, bare = both(machines)
    tip = remote_sha(bare)
    save(a, path, payload)
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]
    repo.git(a, "add", "-f", "--", path)
    repo.git(a, *identity, "commit", "-m", "unsafe history")
    if remove:
        repo.git(a, "rm", "--", path)
        repo.git(a, *identity, "commit", "-m", "remove unsafe file")
    edit(a, title="next")
    git = repo.git

    def no_push(root, *args, **kwargs):
        assert args[0] != "push", "Unsafe history reached push"
        return git(root, *args, **kwargs)

    monkeypatch.setattr(repo, "git", no_push)
    state = run(a)
    assert state["last_error"]
    assert payload.decode() not in state["last_error"]
    assert json.loads(repo.safe(a, "run/sync/state.json").read_text())["last_error"] == state["last_error"]
    assert remote_sha(bare) == tip
    reachable = subprocess.run(
        ["git", "--git-dir", str(bare), "rev-list", "--objects", "orch-state"],
        capture_output=True,
        check=True,
    ).stdout
    assert path.encode() not in reachable


@pytest.mark.parametrize(
    "broken",
    [
        None,
        b'{"general": true,',
        b'{"id":"t_abc123"}',
        step.encoded(ticket(note="x" * 1_000_000)),
        b"x" * 25_000_001,
    ],
)
@pytest.mark.parametrize("artifact_change", ["edit", "delete"])
def test_broken_tracked_ticket_kept_on_remote(machines, broken, artifact_change):
    a, b, bare = both(machines)
    save(a, ART, b"original artifact")
    success(a)
    before = step.entries(a, "HEAD")
    original = (a / ".orch" / TICKET).read_bytes()
    if broken is None:
        (a / ".orch" / TICKET).unlink()
    else:
        save(a, value=broken)
    if artifact_change == "delete":
        (a / ".orch" / ART).unlink()
    else:
        save(a, ART, b"local artifact change")
    new_artifact = "tickets/t_abc123/artifacts/new.txt"
    save(a, new_artifact, b"not synced this round")
    # Force a new pushed tree so preservation is checked alongside real progress.
    other = "tickets/t_second.json"
    save(a, other, ticket() | {"id": "t_second"})
    state = success(a)
    if broken is None:
        assert state["skipped"] == []
        assert state["notices"] == [f"Restored a missing ticket file: {TICKET}"]
    else:
        assert "Ticket t_abc123 has a problem and was not synced" in str(state["skipped"])
    assert (a / ".orch" / TICKET).read_bytes() == (original if broken is None else broken)
    for path in (TICKET, ART):
        assert step.entries(a, "HEAD")[path] == before[path]
        remote_blob = subprocess.run(
            ["git", "--git-dir", str(bare), "show", "orch-state:" + path], capture_output=True, check=True
        ).stdout
        assert remote_blob == step.blob(a, before[path])
    assert new_artifact not in tracked(a)
    success(b)
    assert tracked(b) == {TICKET, ART, other}
    assert (b / ".orch" / TICKET).read_bytes() == original
    assert (b / ".orch" / ART).read_bytes() == b"original artifact"


def plain_wont():
    return {
        "id": "c1",
        "text": "Email finance",
        "done": False,
        "evidence": [],
        "wont_do": True,
        "reason": "Not needed",
        "wont_by": "human:Pat",
    }


@pytest.mark.parametrize("side", ["local", "remote"])
def test_synced_wont_do_is_a_plain_field_merged_under_the_ticket_lock(machines, monkeypatch, side):
    a, b, _ = both(machines)
    check = plain_wont()
    edit(a, title="Remote change")
    edit(b, note="Local change")
    edit(b if side == "local" else a, checklist=[check])
    success(a)
    sync_apply, merge_document, write = step.tickets.sync_apply, step.merge_document, step.write
    active, checked = {}, {}

    @contextlib.contextmanager
    def locked(root, tid):
        with sync_apply(root, tid):
            token = object()
            active[tid] = token
            try:
                yield
            finally:
                active.pop(tid)

    def merged(root, path, *args):
        doc = merge_document(root, path, *args)
        if path == TICKET and "t_abc123" in active:
            checked["lock"] = active["t_abc123"]
            checked["data"] = step.encoded(doc)
        return doc

    def written(root, path, data):
        if root == b and path == TICKET:
            assert checked["lock"] is active["t_abc123"]
            assert checked["data"] == data
            checked["written"] = True
        return write(root, path, data)

    monkeypatch.setattr(step.tickets, "sync_apply", locked)
    monkeypatch.setattr(step, "merge_document", merged)
    monkeypatch.setattr(step, "write", written)
    success(b)
    assert checked["written"]
    result = load(b)
    assert result["checklist"][0]["wont_do"] is True and result["checklist"][0]["wont_by"] == "human:Pat"
    assert result["title"] == "Remote change" and result["note"] == "Local change"
    assert (b / ".orch" / TICKET).read_bytes() == repo.git(b, "show", "HEAD:" + TICKET).stdout


def test_idle_syncs_and_one_edit_converge_without_churn(machines, monkeypatch):
    a, b, bare = machines
    save(a, value=ticket(revision=7))
    success(a)
    success(b)
    success(a)
    tip = remote_sha(bare)
    content = (a / ".orch" / TICKET).read_bytes()
    assert (b / ".orch" / TICKET).read_bytes() == content
    assert step.oid(a, "HEAD") == step.oid(b, "HEAD") == tip.decode()
    git, write = repo.git, step.write
    with monkeypatch.context() as m:

        def no_commit_or_push(root, *args, **kwargs):
            assert "commit-tree" not in args and args[0] != "push"
            return git(root, *args, **kwargs)

        def no_ticket_write(root, path, data):
            assert path != TICKET
            return write(root, path, data)

        m.setattr(repo, "git", no_commit_or_push)
        m.setattr(step, "write", no_ticket_write)
        for root in (a, b, a, b, a, b):
            success(root)
            assert remote_sha(bare) == tip
            assert step.oid(root, "HEAD") == tip.decode()
            assert (root / ".orch" / TICKET).read_bytes() == content
            assert load(root)["revision"] == 7
    edit(a, title="One real edit", revision=8)
    success(a)
    edited = remote_sha(bare)
    assert edited != tip
    assert repo.git(a, "rev-list", "--count", f"{tip.decode()}..{edited.decode()}").stdout.strip() == b"1"
    assert repo.git(a, "rev-parse", "HEAD^").stdout.strip() == tip
    for root in (b, a, b):
        success(root)
        assert remote_sha(bare) == edited
        assert step.oid(root, "HEAD") == edited.decode()
        assert load(root)["revision"] == 8
    assert (a / ".orch" / TICKET).read_bytes() == (b / ".orch" / TICKET).read_bytes()


def test_new_remote_ticket_history_is_kept_as_written(machines):
    a, b, _ = machines
    line = {"at": NOW, "by": "human:lindenmann", "text": "Looks good"}
    save(b, value=ticket() | {"history": [line], "status": "done"})
    success(b)
    success(a)
    assert load(a)["history"] == [line]  # kept as written
    success(b)
    success(a)
    assert load(a)["history"] == [line]
    assert load(b)["history"] == [line]


def test_first_sync_marks_ownership_before_import(machines, monkeypatch):
    from orch import runs, tickets

    a, b, _ = machines
    value = ticket() | {
        "sessions": [{"id": "peer-session", "agent": "claude", "host": runs.host(), "last_used": NOW}]
    }
    save(a, value=value)
    success(a)
    marker = b / ".orch/run/own-sessions.adopted"
    assert json.loads(marker.read_text()) == {"adopted": True}
    assert not (b / ".orch" / TICKET).exists()
    original = repo.git

    def git(root, *args, **kwargs):
        if root == b and args[0] == "fetch":
            assert json.loads(marker.read_text()) == {"adopted": True}
            assert not (b / ".orch" / TICKET).exists()
        return original(root, *args, **kwargs)

    monkeypatch.setattr(repo, "git", git)
    success(b)
    assert json.loads(marker.read_text()) == {"adopted": True}
    assert "sessions" not in load(b)  # normal sync also strips peer session metadata
    # Even if peer session metadata later arrives on disk, it cannot be adopted.
    save(b, value=load(b) | {"sessions": value["sessions"]})
    assert tickets.sessions_for(b, value["id"], load(b), "claude", runs.host()) is None


@pytest.mark.parametrize("broken", [b'{"id":"t_abc123"}', step.encoded(ticket(note="x" * 1_000_000))])
def test_unsyncable_local_ticket_does_not_stop_sync(machines, broken):
    # Fable A2: a peer edit to a ticket whose live file stage keeps out made every tick "busy", after
    # partial writes, and nothing was pushed or pulled again.
    a, b, _ = both(machines)
    save(b, value=broken)
    other = "tickets/t_second.json"
    save(a, other, ticket() | {"id": "t_second"})
    edit(a, title="Peer edit")
    success(a)
    for _ in range(2):
        state = success(b)
    assert (b / ".orch" / TICKET).read_bytes() == broken  # the local file is never overwritten
    assert load(a)["title"] == "Peer edit"
    assert json.loads((b / ".orch" / other).read_text())["id"] == "t_second"  # the rest still arrives
    assert "Ticket t_abc123 has a problem" in str(state["skipped"])
    save(b, "tickets/t_third1.json", ticket() | {"id": "t_third1"})
    success(b)
    success(a)
    assert (a / ".orch/tickets/t_third1.json").exists()  # and this machine still pushes
    assert b"Peer edit" in repo.git(b, "show", "HEAD:" + TICKET).stdout  # the peer's edit is not reverted


def test_unapplied_path_is_a_needs_row_until_it_applies(machines):
    # An A2 skip is not only a notice in state.json: the person sees it in Needs, and it clears itself.
    from pathlib import Path

    from jsonschema import Draft202012Validator

    from orch_sync import needs

    a, b, _ = both(machines)
    save(b, value=b'{"id":"t_abc123"}')  # a local file sync keeps out (broken)
    edit(a, title="Peer edit")
    success(a)
    for _ in range(2):
        state = success(b)
        assert TICKET in state["unapplied"]
        (need,) = [r for r in needs.rows(b) if r["kind"] == "sync:unapplied"]
        assert need["text"] == "A file couldn't be updated: t_abc123.json. orch will try again."
        assert need["cli"] == "orch sync status --json" and need["ticket"] == "t_abc123"
        assert (
            need["tone"] == "warn"
            and "answer" not in need
            and need["since"] == re.sub(r"\.\d+(?=Z$)", "", state["unapplied"][TICKET])
        )  # whole seconds, as the core takes them
        schema = json.loads((Path(__file__).resolve().parents[3] / "contracts/needs.schema.json").read_text())
        Draft202012Validator(schema).validate(needs.rows(b))
    # the file can be synced again: it applies (as a local edit)
    save(b, value=ticket() | {"title": "Fixed here"})
    state = success(b)
    assert "unapplied" not in state
    assert not [r for r in needs.rows(b) if r["kind"] == "sync:unapplied"]
    assert repo.safe(b, TICKET).read_bytes() == step.blob(b, step.entries(b, "HEAD")[TICKET])


def test_apply_checks_every_path_before_the_first_write(machines, monkeypatch):
    a, b, _ = both(machines)
    save(a, ART, b"artifact")
    success(a)
    success(b)
    success(a)
    edit(a, title="Remote title")
    save(a, ART, b"remote artifact")
    success(a)
    apply, writes = step.apply, []

    def agent_write(root, old, new, state, merges=None):
        save(root, ART, b"agent edit")  # sorts after the ticket path, which used to be written already
        return apply(root, old, new, state, merges)

    write = step.write

    def recorded(root, path, data):
        writes.append(path)
        return write(root, path, data)

    monkeypatch.setattr(step, "apply", agent_write)
    monkeypatch.setattr(step, "write", recorded)
    before = (b / ".orch" / TICKET).read_bytes()
    assert "busy" in run(b)["last_error"]
    assert (b / ".orch" / TICKET).read_bytes() == before
    assert not [p for p in writes if p.startswith("tickets/")]


def test_a_crash_of_any_kind_is_recorded_not_raised(machines, monkeypatch):
    # Fable A4/B14: hostile data shapes raised TypeError/KeyError out of every tick, unseen.
    a, b, _ = both(machines)
    edit(a, title="Remote")
    success(a)

    def broken(*args, **kwargs):
        raise TypeError("hostile shape")

    monkeypatch.setattr(step, "merged_tree", broken)
    state = run(b)
    assert state["last_error"] == "Sync stopped: TypeError"
    recorded = json.loads((b / ".orch/run/sync/state.json").read_text())
    assert recorded["last_error"] == "Sync stopped: TypeError"


def test_merge_never_moves_local_files_by_rename_detection(machines):
    # Fable A5: git's (directory) rename detection moved a local new file into another ticket's folder.
    a, b, _ = both(machines)
    save(a, "tickets/t_second.json", ticket() | {"id": "t_second"})
    for i in range(25):
        save(a, f"tickets/t_abc123/artifacts/keep{i}.txt", f"keep {i}".encode())
    for i in range(5):
        save(a, f"tickets/t_abc123/artifacts/sub/f{i}.txt", f"moved file {i}\n".encode() * 20)
    success(a)
    success(b)
    for i in range(5):
        old, new = f"tickets/t_abc123/artifacts/sub/f{i}.txt", f"tickets/t_second/artifacts/sub/f{i}.txt"
        save(a, new, (a / ".orch" / old).read_bytes())
        (a / ".orch" / old).unlink()
    success(a)
    local_new = "tickets/t_abc123/artifacts/sub/new.txt"
    save(b, local_new, b"local new file")
    success(b)
    assert (b / ".orch" / local_new).read_bytes() == b"local new file"
    assert not (b / ".orch/tickets/t_second/artifacts/sub/new.txt").exists()
    assert local_new in tracked(b)


def test_several_merge_bases_pause_without_files(machines, tmp_path):
    # Fable A5: with two merge bases git builds a virtual base by a text merge of the JSON. A file-less pause
    # (its own Needs row) instead, with nothing written.
    from orch_sync import pause

    _, b, _ = both(machines)
    head = step.oid(b, "HEAD")
    tree = step.oid(b, "HEAD^{tree}")

    def commit(message, *parents):
        args = [v for p in parents for v in ("-p", p)]
        return repo.git(b, *ID, "commit-tree", tree, *args, input=message.encode()).stdout.decode().strip()

    left, right = commit("left\n", head), commit("right\n", head)
    ours, theirs = commit("ours\n", left, right), commit("theirs\n", right, left)
    assert len(repo.git(b, "merge-base", "--all", ours, theirs).stdout.split()) == 2
    before = (b / ".orch" / TICKET).read_bytes()
    with pytest.raises(pause.Pause) as caught:
        step.merged_tree(b, ours, theirs, tmp_path / "index", NOW)
    assert caught.value.kind == pause.HISTORY and caught.value.files == []
    state = {}
    pause.capture(b, state, caught.value, theirs, NOW)
    assert state["paused"]["files"] == [] and state["paused"]["kind"] == pause.HISTORY
    assert (b / ".orch" / TICKET).read_bytes() == before


def test_case_only_rename_never_loses_the_file(machines):
    # Fable A6/B13: on a case-insensitive disk the rename's delete half removed the only copy, and the
    # deletion then spread to every machine. It now pauses for a person instead.
    a, b, bare = both(machines)
    old = "tickets/t_abc123/artifacts/report.txt"
    new = "tickets/t_abc123/artifacts/Report.txt"
    save(a, old, b"the report")
    for i in range(9):  # so the deletion threshold does not hide the rename
        save(a, f"tickets/t_abc123/artifacts/other{i}.txt", b"other")
    success(a)
    success(b)
    repo.git(a, "mv", "-f", "--", old, new)
    hostile(a, bare, ["commit", "-m", "case-only rename"])
    tip = remote_sha(bare)
    state = run(b)
    assert state["paused"]
    assert any(p.name.lower() == "report.txt" for p in (b / ".orch/tickets/t_abc123/artifacts").iterdir())
    assert b"the report" in [p.read_bytes() for p in (b / ".orch/tickets/t_abc123/artifacts").iterdir()]
    assert remote_sha(bare) == tip


def test_incoming_truncation_counts_as_removal(machines):
    # Fable A7: overwriting every artifact with nothing passed the deletion threshold.
    a, b, _ = both(machines)
    names = [f"tickets/t_abc123/artifacts/r{i}.txt" for i in range(8)]
    for name in names:
        save(a, name, b"real content\n" * 50)
    success(a)
    success(b)
    for name in names:
        save(a, name, b"")
    success(a)
    state = run(b)
    assert state["paused"] and "removed" in state["paused"]["reason"]
    assert all((b / ".orch" / name).read_bytes() == b"real content\n" * 50 for name in names)


def test_fetch_takes_only_the_state_branch(machines):
    # Fable A11/B3: every remote branch was fetched, unbounded and never validated.
    a, b, _ = both(machines)
    save(a, ART, b"junk " * 1000)
    repo.git(a, "add", "--", ART)
    repo.git(a, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-m", "junk")
    repo.git(a, "push", "origin", "HEAD:refs/heads/junk")
    repo.git(a, "reset", "--hard", "HEAD^")
    success(b)
    refs = repo.git(b, "for-each-ref", "--format=%(refname)").stdout.decode().split()
    assert "refs/remotes/origin/junk" not in refs
    assert "refs/remotes/origin/orch-state" in refs


def test_first_sync_to_an_empty_remote_is_not_offline(machines):
    a, _, _ = machines
    save(a)
    assert success(a)["ahead"] == 0


def test_tree_listing_is_bounded(ready, monkeypatch):
    from orch_sync import incoming

    head = repo.git(ready, "rev-parse", "HEAD").stdout.decode().strip()
    monkeypatch.setattr(incoming, "TREE_BYTES", 10)
    index = ready / ".orch/run/sync/bomb-index"
    repo.git(ready, "read-tree", "--empty", index=index)
    obj = repo.git(ready, "hash-object", "-w", "--stdin", input=b"x").stdout.decode().strip()
    for i in range(20):
        repo.git(ready, "update-index", "--add", "--cacheinfo", f"100644,{obj},f{i}", index=index)
    tree = repo.git(ready, "write-tree", index=index).stdout.decode().strip()
    with pytest.raises(repo.Refused, match="Too many files"):
        incoming.tree(ready, tree)
    assert incoming.tree(ready, head) == []


@pytest.mark.parametrize("hostile_value", ["counter", "key"])
def test_peer_cannot_exhaust_ticket_numbers(machines, hostile_value):
    # Fable A9/B9: the merge takes the max, so one hostile number could never come back down.
    a, b, bare = both(machines)
    save(b, "ticket-counter.json", {"last": 3})
    success(b)
    success(a)
    if hostile_value == "counter":
        save(a, "ticket-counter.json", {"last": 900_000_000})
    else:
        save(a, "tickets/t_far001.json", ticket() | {"id": "t_far001", "key": "AB-900000000"})
    repo.git(a, "add", "--", "ticket-counter.json", "tickets")
    hostile(a, bare, ["commit", "-m", "jump"])
    state = run(b)
    assert state["paused"] and "jumped" in state["paused"]["reason"]
    assert json.loads((b / ".orch/ticket-counter.json").read_text())["last"] == 3


@pytest.mark.parametrize(
    "counter", [b"[]", b'{"last": "x"}', b'{"last": -1}', step.encoded({"last": 1, "pad": "x" * 5000})]
)
def test_counter_schema_is_strict(machines, counter):
    a, b, bare = both(machines)
    save(a, "ticket-counter.json", counter)
    repo.git(a, "add", "--", "ticket-counter.json")
    hostile(a, bare, ["commit", "-m", "counter"])
    live = b / ".orch/ticket-counter.json"
    before = live.read_bytes() if live.exists() else None
    state = run(b)
    assert state["last_error"] and "Traceback" not in state["last_error"]
    assert (live.read_bytes() if live.exists() else None) == before


def test_first_push_reaches_an_empty_remote_and_a_second_run_is_quiet(machines):
    a, _b, bare = machines
    save(a)
    success(a)
    first = remote_sha(bare)
    assert tracked(a) == {TICKET}
    success(a)
    assert remote_sha(bare) == first


def test_first_push_to_a_new_address_sends_the_whole_history_there(machines, tmp_path, monkeypatch):
    a, _b, old = machines
    save(a)
    success(a)
    new = tmp_path / "new.git"
    subprocess.run(["git", "init", "--bare", str(new)], capture_output=True, check=True)
    assert set_remote(a, new) == 0
    success(a)
    assert remote_sha(new)
    assert remote_sha(old)  # the old address is left as it was


def test_crlf_files_arrive_byte_for_byte(machines):
    a, b, _bare = machines
    raw = json.dumps(ticket(), indent=2).replace("\n", "\r\n").encode()
    save(a, value=raw)
    art = b"line one\r\nline two\r\n"
    save(a, ART, art)
    success(a)
    success(b)
    assert (b / ".orch" / ART).read_bytes() == art
    assert (b / ".orch" / TICKET).read_bytes() == raw


def test_a_ticket_file_with_a_bom_stays_here_and_the_rest_still_syncs(machines):
    # A Windows editor adds a BOM; strict loading refuses it, so the ticket is named and kept local, never lost
    a, b, _bare = machines
    raw = b"\xef\xbb\xbf" + json.dumps(ticket()).encode()
    save(a, value=raw)
    other = "tickets/t_other1.json"
    save(a, other, ticket() | {"id": "t_other1"})
    state = success(a)
    assert any("t_abc123" in line for line in state["skipped"])
    success(b)
    assert (a / ".orch" / TICKET).read_bytes() == raw
    assert not (b / ".orch" / TICKET).exists() and (b / ".orch" / other).exists()


def test_step_lock_blocks_a_second_holder_and_frees_itself(root):
    configure(root)
    with step.step_lock(root):
        with pytest.raises(repo.Refused, match="already running"), step.step_lock(root):
            pass
        assert run(root)["last_error"]  # a step meanwhile ends with a message, never a crash
    with step.step_lock(root):
        pass
    assert not repo.safe(root, "run/sync/step.lock").exists()


def test_step_lock_is_freed_when_the_holder_fails(root):
    configure(root)
    with pytest.raises(RuntimeError), step.step_lock(root):
        raise RuntimeError("boom")
    assert not repo.safe(root, "run/sync/step.lock").exists()


def test_step_lock_of_a_dead_holder_is_taken_over(root):
    configure(root)
    dead = subprocess.Popen(["git", "--version"], stdout=subprocess.DEVNULL)
    dead.wait()
    p = repo.safe(root, "run/sync/step.lock")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"{dead.pid} -")
    with step.step_lock(root):
        assert p.read_text().split()[0] != str(dead.pid)
    assert not p.exists()


def test_step_lock_left_empty_by_a_killed_holder_is_taken_over_after_a_while(root):
    configure(root)
    p = repo.safe(root, "run/sync/step.lock")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("")  # killed between creating the file and writing its token
    with pytest.raises(repo.Refused, match="already running"), step.step_lock(root):
        pass  # a fresh empty file may be a holder that is writing its token right now
    old = time.time() - step.LOCK_EMPTY_AFTER - 5
    os.utime(p, (old, old))
    with step.step_lock(root):
        assert p.read_text().split()[0] == str(os.getpid())
    assert not p.exists()


def test_step_lock_holder_survives_its_lock_file_being_removed(root):
    configure(root)
    with step.step_lock(root):
        repo.safe(root, "run/sync/step.lock").unlink()
    assert not repo.safe(root, "run/sync/step.lock").exists()


def test_first_join_keeps_the_local_history_and_never_stacks_new_starts(machines, tmp_path, monkeypatch):
    a, _, _ = both(machines)
    edit(a, title="Local history worth keeping")
    success(a)
    old = step.oid(a, "HEAD")
    bare = tmp_path / "second.git"
    subprocess.run(["git", "init", "--bare", str(bare)], capture_output=True, check=True)
    configure(a, bare)
    with monkeypatch.context() as m:  # not monkeypatch.undo(): that also drops the conftest's private HOME
        m.setattr(repo, "push", lambda *_a, **_k: (_ for _ in ()).throw(repo.Refused("offline")))
        assert run(a)["last_error"] == "offline"
        started = step.oid(a, "HEAD")
        # the older history keeps a name, not only the reflog
        assert step.oid(a, step.KEPT_HISTORY + old) == old
        assert run(a)["last_error"] == "offline"
        assert step.oid(a, "HEAD") == started  # a second failed pass reuses the new start
    success(a)
    assert remote_sha(bare).decode() == started == step.oid(a, "HEAD")
    assert old not in repo.git(a, "rev-list", "HEAD").stdout.decode()  # the new address never gets it


# ORCH-5832: built in parts, so no scan reads these lines of the test as real passwords
WORDS = {
    "password-line": "DB_PASSWORD=" + "Kx9!vQ2mT7#pL4zR",
    "address-login": "postgres://app:" + "Kx9vQ2mT7pL4zR@db.internal/prod",
    "bearer": "Authorization: Bearer " + "Kx9vQ2mT7pL4zRw8Ns3",
}


@pytest.mark.parametrize("line", WORDS.values(), ids=WORDS)
@pytest.mark.parametrize("path", [ART, TICKET])
def test_backup_pauses_before_a_password_leaves(machines, path, line):
    a, _, bare = both(machines)
    tip = remote_sha(bare)
    if path == TICKET:
        edit(a, note=f"how to connect:\n{line}\n")
    else:
        save(a, path, f"notes\n{line}\n".encode())
    state = run(a)
    assert state["last_error"] and line not in state["last_error"]
    assert state["paused"]["files"] == [path]
    assert remote_sha(bare) == tip


def test_a_password_line_the_remote_already_has_pauses_nothing(machines):
    a, b, bare = both(machines)
    data = f"{WORDS['password-line']}\n".encode()
    save(a, ART, data)
    repo.git(a, "add", "--", ART)
    hostile(a, bare, ["commit", "-m", "sent before this check"])
    success(a)
    success(b)
    edit(a, title="next")
    success(a)
    assert (b / ".orch" / ART).read_bytes() == data


def test_a_backup_that_sends_nothing_keeps_going(tmp_path):
    (tmp_path / ".orch").mkdir()
    configure(tmp_path)
    save(tmp_path)
    save(tmp_path, ART, f"{WORDS['password-line']}\n".encode())
    success(tmp_path)
    assert ART in tracked(tmp_path)


def test_what_is_about_to_be_pushed_is_checked_whatever_the_settings_say(tmp_path):
    (tmp_path / ".orch").mkdir()  # no remote set: the settings say this backup sends nowhere
    configure(tmp_path)
    save(tmp_path)
    success(tmp_path)
    data = f"{WORDS['password-line']}\n".encode()
    assert pause.findings(tmp_path, ART, data) == []
    assert pause.findings(tmp_path, ART, data, leaving=True)
