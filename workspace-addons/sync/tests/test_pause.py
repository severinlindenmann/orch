import json
import subprocess
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from test_step import ART, NOW, TICKET, at, run, save, success, ticket, tracked
from test_two_machines import both, edit, hostile, load, machines, remote_sha

from orch_sync import approval, cli, needs, pause, repo, step

__all__ = ["machines"]


@pytest.mark.parametrize("keep", ["mine", "theirs"])
def test_artifact_keep_both(machines, keep, monkeypatch):
    a, b, bare = both(machines)
    save(a, ART, b"base")
    success(a)
    success(b)
    save(a, ART, b"remote")
    save(b, ART, b"local")
    success(a)
    result = run(b)
    assert result["paused"]["files"] == [ART]
    assert result["paused"]["remote_sha"] == remote_sha(bare).decode()
    assert repo.safe(b, "run/sync/theirs/" + ART).read_bytes() == b"remote"
    tip = remote_sha(bare)
    with monkeypatch.context() as m:
        m.setattr(repo, "git", lambda *a, **k: pytest.fail("Paused tick called git"))
        assert run(b) == result
    assert repo.safe(b, ART).read_bytes() == b"local"
    rows = needs.rows(b)
    assert rows[0]["id"].startswith("sync:paused:")
    assert rows[0]["answer"]["options"] == ["Keep mine", "Keep theirs"]
    assert all(len(r["text"]) <= 500 and "git" not in r["text"].lower() for r in rows)
    assert remote_sha(bare) == tip
    result = pause.resolve(b, ART, keep, now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert repo.safe(b, ART).read_bytes() == (b"local" if keep == "mine" else b"remote")
    if keep == "theirs":
        assert repo.safe(b, ART).with_name(f"a (mine {NOW[:10]}).txt").read_bytes() == b"local"
    success(a)
    success(b)


def test_changed_choice_asks_again_instead_of_busy_forever(machines):
    # Fable B7: a chosen file edited before the last choice made every later run "busy", unresolvable.
    a, b, _ = both(machines)
    other = "tickets/t_abc123/artifacts/b.txt"
    for path in (ART, other):
        save(a, path, b"base")
    success(a)
    success(b)
    for path in (ART, other):
        save(a, path, b"remote")
        save(b, path, b"local")
    success(a)
    assert sorted(run(b)["paused"]["files"]) == sorted([ART, other])
    assert pause.resolve(b, ART, "theirs", now=NOW)["paused"]
    save(b, ART, b"agent edit after the choice")
    result = pause.resolve(b, other, "theirs", now=NOW)
    assert result["paused"]["files"] == [ART] and "choose again" in result["paused"]["reason"]
    result = pause.resolve(b, ART, "mine", now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert repo.safe(b, ART).read_bytes() == b"agent edit after the choice"


def test_remote_moves_recompute_before_resolution(machines):
    a, b, _ = both(machines)
    save(a, ART, b"base")
    success(a)
    success(b)
    save(a, ART, b"remote one")
    save(b, ART, b"local")
    success(a)
    run(b)
    save(a, ART, b"remote two")
    success(a)
    result = pause.resolve(b, ART, "theirs", now=NOW)
    assert result["review_again"] and result["paused"]
    assert repo.safe(b, ART).read_bytes() == b"local"
    assert repo.safe(b, "run/sync/theirs/" + ART).read_bytes() == b"remote two"


@pytest.mark.parametrize("path", [TICKET, ART])
@pytest.mark.parametrize("keep", ["mine", "theirs"])
def test_deletion_pause_preserves_survivor(machines, path, keep):
    a, b, bare = both(machines)
    save(a, ART, b"keep this")
    extra = [f"tickets/t_abc123/artifacts/x{n}.txt" for n in range(5)] if path == ART else []
    for name in extra:  # ORCH-3836: one file of a few is no "many"; six are
        save(a, name, b"more")
    success(a)
    success(b)
    repo.git(a, "rm", "--", path, *extra)
    hostile(a, bare, ["commit", "-m", "remove"])
    before = repo.safe(b, path).read_bytes()
    assert path in run(b)["paused"]["files"]
    result = pause.resolve(b, path, keep, now=NOW)
    if extra:  # the other removed files still wait for their choice
        assert path not in result["paused"]["files"], result
    else:
        assert not result.get("last_error"), result
    assert repo.safe(b, path).read_bytes() == before


def plain_pause(root, body):
    """A pause is a plain entry in state.json."""
    return body


def plain_args(*_args, **_kw):
    """The arguments a plain `orch sync` choice carries (the choice just runs)."""
    return SimpleNamespace(by=None)


@pytest.mark.parametrize("keep", ["mine", "theirs"])
def test_rewritten_pause_resolves(machines, keep):
    a, b, _ = both(machines)
    tree = step.oid(a, "HEAD^{tree}")
    new = step.commit(a, tree, [], at(13))
    repo.git(a, "push", "--force", "origin", f"{new}:orch-state")
    assert run(b)["paused"]["reason"] == "The remote history was rewritten"
    result = pause.resolve(b, TICKET, keep, now=NOW)
    assert not result.get("last_error"), result
    success(b)


def test_invalid_incoming_keep_mine(machines):
    a, b, bare = both(machines)
    save(a, value=b'{"broken":')
    repo.git(a, "add", "--", TICKET)
    hostile(a, bare, ["commit", "-m", "broken"])
    before = load(b)
    assert run(b)["paused"]
    with pytest.raises(ValueError):
        pause.resolve(b, TICKET, "theirs", now=NOW)
    assert load(b) == before
    result = pause.resolve(b, TICKET, "mine", now=NOW)
    assert not result.get("last_error"), result
    assert load(b) == before


def test_needs_contract(machines):
    from pathlib import Path

    a, b, _ = both(machines)
    edit(a, ext={"automation": {"enabled": True}})
    success(a)
    success(b)
    schema = json.loads((Path(__file__).resolve().parents[3] / "contracts/needs.schema.json").read_text())
    Draft202012Validator(schema).validate(needs.rows(b))


def test_ticket_theirs_preserves_history_and_sessions(machines, monkeypatch):
    a, b, _ = both(machines)
    shared = {"at": NOW, "by": "human:Pat", "text": "Already local"}
    remote = {"at": NOW, "by": "human:Pat", "text": "Remote claim"}
    edit(a, history=[shared])
    edit(b, history=[shared])
    success(a)
    success(b)
    edit(a, title="Remote title", history=[shared, remote])
    success(a)
    edit(b, title="Local title")
    original = step.merge.merge_ticket
    with monkeypatch.context() as m:
        m.setattr(step.merge, "merge_ticket", lambda *a, **k: None)
        assert run(b)["paused"]["files"] == [TICKET]
    assert step.merge.merge_ticket is original
    result = pause.resolve(b, TICKET, "theirs", plain_args(), now=NOW)
    assert not result.get("last_error"), result
    assert load(b)["title"] == "Remote title"
    assert shared in load(b)["history"]
    assert remote in load(b)["history"]
    assert any(
        "Local title" in h["text"] and "my version before sync" in h["text"] for h in load(b)["history"]
    )


def test_ext_name_count_is_capped(machines):
    a, b, bare = both(machines)
    edit(a, ext={f"addon-{i}": {} for i in range(65)})
    repo.git(a, "add", "--", TICKET)
    hostile(a, bare, ["commit", "-m", "many ext names"])
    assert run(b)["last_error"]
    assert not approval.held(b)


def test_needs_commands_cannot_be_injected(machines):
    # Fable B5: a peer-chosen ext name went unquoted into the suggested command.
    import shlex

    a, b, bare = both(machines)
    edit(a, ext={"x; touch PWNED #": {"run": True}})
    repo.git(a, "add", "--", TICKET)
    hostile(a, bare, ["commit", "-m", "evil ext name"])
    state = run(b)
    assert state["last_error"]
    assert "x; touch" not in json.dumps(load(b))
    assert not approval.held(b)
    for row in needs.rows(b):
        assert "touch" not in row["cli"] and "touch" not in row["text"]
    # A planted held file without the shape of one is no held change: no row at all.
    block = {"ticket": "t_other1", "addon": "a b;c", "value": 1, "hash": "h", "since": NOW}
    step.write(b, "run/sync/held/t_abc123-x.json", step.encoded(block))
    assert not [r for r in needs.rows(b) if r["kind"] == "sync:held"]
    # One whose name is no installed add-on's: the name never reaches the row (LOW-7); nothing to run.
    step.write(b, "run/sync/held/t_abc123-x.json", step.encoded({**block, "ticket": "t_abc123"}))
    held = [r for r in needs.rows(b) if r["kind"] == "sync:held"]
    assert "a b;c" not in held[0]["text"] and "an add-on not installed here" in held[0]["text"]
    assert shlex.split(held[0]["cli"]) == ["orch", "sync", "needs", "--json"] and "answer" not in held[0]


def test_saved_copy_tamper_refused(machines):
    a, b, _ = both(machines)
    save(a, ART, b"base")
    success(a)
    success(b)
    save(a, ART, b"remote")
    save(b, ART, b"local")
    success(a)
    run(b)
    repo.safe(b, "run/sync/theirs/" + ART).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="does not match"):
        pause.resolve(b, ART, "theirs", now=NOW)
    assert repo.safe(b, ART).read_bytes() == b"local"


def test_inert_manifest_is_local_authority(machines, monkeypatch):
    a, b, _ = both(machines)
    edit(a, ext={"example": {"data": 42}})
    success(a)
    monkeypatch.setattr(approval.addons, "discover", lambda: {"example": {"ticket_ext_inert": True}})
    success(b)
    assert load(b)["ext"]["example"] == {"data": 42}
    assert not approval.held(b)


@pytest.mark.parametrize("incoming_at", ["2001-01-01T00:00:00Z", at(13)])
def test_concurrent_keys_pause_identically_without_moving_local_keys(machines, incoming_at, tmp_path):
    from test_step import ticket

    a, b, _ = both(machines)
    first = "tickets/t_first1.json"
    second = "tickets/t_later1.json"
    save(
        a,
        first,
        ticket() | {"id": "t_first1", "key": "DM1-13", "title": "Incoming", "created_at": incoming_at},
    )
    save(b, second, ticket() | {"id": "t_later1", "key": "DM1-13", "title": "Local"})
    save(b, "ticket-counter.json", {"last": 14})
    success(a)
    before = repo.safe(b, second).read_bytes()
    result = run(b)
    assert result["paused"]["files"] == [first, second]
    assert repo.safe(b, second).read_bytes() == before
    assert not repo.safe(b, first).exists()
    assert json.loads(repo.safe(b, "ticket-counter.json").read_text())["last"] == 14
    b_need = needs.rows(b)[0]
    assert b_need["text"] == "Two tickets have the same number DM1-13. Which keeps it?"
    assert b_need["answer"]["options"] == ["Incoming (t_first1)", "Local (t_later1)"]

    # Exchange the offline heads in the opposite direction, before any resolution (through a clean bare
    # repository: sync only talks to an inspected bare local remote, never to another machine's .git).
    exchange = tmp_path / "exchange.git"
    subprocess.run(["git", "init", "--bare", str(exchange)], capture_output=True, check=True)
    repo.git(b, "push", str(exchange), "refs/heads/orch-state:refs/heads/orch-state")
    repo.git(a, "fetch", str(exchange), "refs/heads/orch-state")
    remote = step.oid(a, "FETCH_HEAD")
    before = repo.safe(a, first).read_bytes()
    with pytest.raises(pause.Pause) as caught:
        step.merged_tree(a, step.oid(a, "HEAD"), remote, tmp_path / "opposite-index", NOW)
    state = {}
    pause.capture(a, state, caught.value, remote, NOW)
    step.write(a, "run/sync/state.json", step.encoded(state))
    assert needs.rows(a)[0] == b_need
    assert repo.safe(a, first).read_bytes() == before
    assert not repo.safe(a, second).exists()


def test_missing_ticket_need_and_ack(machines):
    a, _, _ = both(machines)
    repo.safe(a, TICKET).unlink()
    success(a)
    assert any(r["id"] == "sync:deleted:t_abc123" for r in needs.rows(a))
    assert cli.main(["--dir", str(a), "deleted", "t_abc123", "--keep", "--json"]) == 0
    assert not any(r["id"] == "sync:deleted:t_abc123" for r in needs.rows(a))


def test_public_visibility_warns_once(root, monkeypatch, capsys):
    from orch_sync import visibility

    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    monkeypatch.setattr(visibility, "remote_visibility", lambda url: "public")
    address = "https://github.com/owner/repository"
    args = ["--dir", str(root), "set", "--mode", "remote", "--remote", address, "--public"]
    assert cli.main(args) == 0
    assert "Anyone can read" in capsys.readouterr().err
    assert cli.main(args) == 0
    assert "Anyone can read" not in capsys.readouterr().err
    assert cli.main(args + ["--kind", "team"]) == 2


def test_artifact_both_changed_even_when_text_merge_is_clean(machines):
    a, b, _ = both(machines)
    save(a, ART, b"first\nsecond\nthird\nfourth\n")
    success(a)
    success(b)
    save(a, ART, b"remote\nsecond\nthird\nfourth\n")
    save(b, ART, b"first\nsecond\nthird\nlocal\n")
    success(a)
    assert run(b)["paused"]["files"] == [ART]
    assert repo.safe(b, ART).read_bytes().endswith(b"local\n")


def test_counter_reserves_old_keys_without_new_clash(machines):
    a, b, _ = both(machines)
    edit(a, ext={"sync": {"old_keys": ["DM1-99"]}})
    success(a)
    success(b)
    assert json.loads(repo.safe(b, "ticket-counter.json").read_text())["last"] == 99


@pytest.mark.parametrize("count", [2, 9])
def test_key_clash_need_respects_contract_with_long_titles(root, count):
    from pathlib import Path

    from orch import history

    history.ensure_key(root)  # a pause is signed with the workspace key (sync on always makes it)
    candidates = [{"id": f"t_test{i:03}", "title": "Long title " * 20} for i in range(count)]
    state = {
        "paused": plain_pause(
            root,
            {
                "files": [f"tickets/{t['id']}.json" for t in candidates],
                "key_clashes": {"DM1-13": candidates},
                "since": NOW,
                "reason": "Key clash",
            },
        )
    }
    step.write(root, "run/sync/state.json", step.encoded(state))
    rows = needs.rows(root)
    schema = json.loads((Path(__file__).resolve().parents[3] / "contracts/needs.schema.json").read_text())
    Draft202012Validator(schema).validate(rows)
    assert len(rows) == 1
    assert len(rows[0]["answer"]["options"]) == (count if count <= 8 else 0)


@pytest.mark.parametrize("reverse", [False, True])
def test_remote_cannot_steal_known_key(machines, reverse):
    from test_step import ticket

    a, b, bare = both(machines)
    if reverse:
        a, b = b, a
    local = "tickets/t_local1.json"
    evil = "tickets/t_evil01.json"
    save(a, local, ticket() | {"id": "t_local1", "key": "DM1-5"})
    success(a)
    success(b)
    before = repo.safe(b, local).read_bytes()
    save(a, local, ticket() | {"id": "t_local1", "key": "DM1-99"})
    save(a, evil, ticket() | {"id": "t_evil01", "key": "DM1-5"})
    repo.git(a, "add", "--", local, evil)
    hostile(a, bare, ["commit", "-m", "steal key"])
    result = run(b)
    assert result["paused"]["key_clashes"]["DM1-5"]
    assert repo.safe(b, local).read_bytes() == before
    assert not repo.safe(b, evil).exists()
    assert needs.rows(b)[0]["cli"].startswith("orch sync keep-key DM1-5")


@pytest.mark.parametrize("current", [0, 40])
def test_keep_key_reserves_live_counter_when_resume_is_offline(machines, monkeypatch, current):
    from orch import config, tickets
    from test_step import ticket

    a, b, bare = both(machines)
    first, second = "tickets/t_first1.json", "tickets/t_later1.json"
    save(a, first, ticket() | {"id": "t_first1", "key": "DM1-5"})
    save(b, second, ticket() | {"id": "t_later1", "key": "DM1-5"})
    save(b, "ticket-counter.json", {"last": current})
    config.set_code(b, "DM1")
    success(a)
    run(b)
    offline = bare.with_name("offline.git")
    original_run = step._run

    def resume_offline(*args, **kwargs):
        bare.rename(offline)
        return original_run(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(step, "_run", resume_offline)
        result = pause.keep_key(
            b,
            "DM1-5",
            "t_later1",
            plain_args(),
            now=NOW,
        )
    assert result["last_error"] and not result.get("paused")
    reserved = max(current, 5) + 1
    assert json.loads(repo.safe(b, "ticket-counter.json").read_bytes())["last"] == reserved
    assert not repo.safe(b, first).exists()
    created = tickets.create(b, "Created offline", "human:Pat")
    assert created["key"] == f"DM1-{reserved + 1}"
    offline.rename(bare)
    for _ in range(2):
        assert not success(b).get("paused")
    assert json.loads(repo.safe(b, first).read_bytes())["key"] == f"DM1-{reserved}"
    assert step.oid(b, "HEAD") == remote_sha(bare).decode()
    for path in (first, second, f"tickets/{created['id']}.json", "ticket-counter.json"):
        assert repo.safe(b, path).read_bytes() == repo.git(b, "show", "HEAD:" + path).stdout


@pytest.mark.parametrize(
    "value", [{"command": "run"}, {"old_keys": ["bad"]}, {"old_keys": [f"DM1-{i}" for i in range(1, 102)]}]
)
def test_invalid_sync_extension_refused(machines, value):
    a, b, bare = both(machines)
    edit(a, ext={"sync": value})
    repo.git(a, "add", "--", TICKET)
    hostile(a, bare, ["commit", "-m", "invalid sync extension"])
    before = repo.safe(b, TICKET).read_bytes()
    assert run(b)["paused"]
    assert repo.safe(b, TICKET).read_bytes() == before


def test_visibility_never_persists_userinfo(root, monkeypatch):
    from orch_sync import visibility

    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    address = "https://person:credential@example.com/owner/repo"
    args = ["--dir", str(root), "set", "--mode", "remote", "--remote", address]
    assert cli.main(args) == 2
    assert not cli.read(root, "visibility")
    # Defense in depth: even if remote validation changes, visibility is sanitized.
    monkeypatch.setattr(repo, "validate_url", lambda url: None)
    monkeypatch.setattr(repo, "set_remote", lambda *a: None)
    monkeypatch.setattr(visibility, "remote_visibility", lambda url: "unknown")
    assert cli.main(args) == 0
    assert cli.read(root, "visibility") == {"https://example.com/owner/repo": "unknown"}


@pytest.mark.parametrize("winner", ["t_local1", "t_evil01"])
def test_keep_key_remote_only_merges_plain_fields(machines, monkeypatch, winner):
    from test_step import ticket

    a, b, bare = both(machines)
    local, evil = "tickets/t_local1.json", "tickets/t_evil01.json"
    save(a, local, ticket() | {"id": "t_local1", "key": "DM1-5"})
    success(a)
    success(b)
    original = json.loads(repo.safe(b, local).read_bytes())
    forged = {
        "id": "c1",
        "text": "Email finance",
        "done": False,
        "evidence": [],
        "wont_do": True,
        "reason": "forged",
        "by": "human:Ann",
        "at": NOW,
        "wont_nonce": "n1",
        "wont_mac": "garbage",
    }
    save(a, local, ticket() | {"id": "t_local1", "key": "DM1-99"})
    save(a, evil, ticket() | {"id": "t_evil01", "key": "DM1-5", "checklist": [forged]})
    repo.git(a, "add", "--", local, evil)
    hostile(a, bare, ["commit", "-m", "forged remote key clash"])
    result = run(b)
    original_write, original_run = step.write, step._run

    def checked_write(root, path, data):
        if root == b and path == evil:
            assert json.loads(data)["checklist"][0]["wont_do"] is True  # a plain field: merged as it came
        original_write(root, path, data)
        keys = [json.loads(p.read_bytes()).get("key") for p in (root / ".orch/tickets").glob("*.json")]
        assert len(keys) == len(set(keys))

    def resume(root, *args):
        if root == b:
            assert not repo.safe(b, evil).exists()
            changed = json.loads(repo.safe(b, local).read_bytes())
            for field in original.keys() | changed.keys():
                if field not in ("key", "ext", "history"):
                    assert changed.get(field) == original.get(field)
        return original_run(root, *args)

    monkeypatch.setattr(step, "write", checked_write)
    monkeypatch.setattr(step, "_run", resume)
    result = pause.keep_key(b, "DM1-5", winner, plain_args(), now=NOW)
    monkeypatch.setattr(step, "_run", original_run)
    assert not result.get("paused") and not result.get("last_error"), result
    success(b)
    for data in (repo.safe(b, evil).read_bytes(), repo.git(b, "show", "HEAD:" + evil).stdout):
        doc = json.loads(data)
        assert doc["checklist"][0]["wont_do"] is True  # plain: the remote's won't-do is kept as it came
        assert (doc["key"] == "DM1-5") == (winner == "t_evil01")
    # Convergence for two honest machines is covered by
    # test_person_keeps_key_without_live_duplicates; A here authored the forgery.


@pytest.mark.parametrize("current", [0, 140])
def test_keep_key_live_counter_only_reserves_selected_numbers(machines, monkeypatch, current):
    from test_step import ticket

    a, b, bare = both(machines)
    local, remote_only = "tickets/t_local1.json", "tickets/t_remote1.json"
    save(a, local, ticket() | {"id": "t_local1", "key": "DM1-5"})
    success(a)
    success(b)
    live_counter = {"last": current, "local_only": 7}  # Fable A9: counter fields are plain ints
    save(b, "ticket-counter.json", live_counter)
    save(
        a,
        local,
        ticket()
        | {
            "id": "t_local1",
            "key": "DM1-99",
            "ext": {"sync": {"old_keys": ["DM1-5"]}},
        },
    )
    save(a, remote_only, ticket() | {"id": "t_remote1", "key": "DM1-5"})
    save(
        a, "ticket-counter.json", {"last": 99_999, "remote_only": 1, "local_only": 999}
    )  # inside the jump cap
    repo.git(a, "add", "--", local, remote_only, "ticket-counter.json")
    hostile(a, bare, ["commit", "-m", "remote counter inflation"])
    run(b)
    # Inspect the reservation before the normal verified merge resumes.
    monkeypatch.setattr(step, "_run", lambda *args: cli.read(b, "state"))
    pause.keep_key(
        b,
        "DM1-5",
        "t_remote1",
        plain_args(),
        now=NOW,
    )
    assert json.loads(repo.safe(b, local).read_bytes())["key"] == "DM1-99"
    assert json.loads(repo.safe(b, "ticket-counter.json").read_bytes()) == {
        **live_counter,
        "last": max(current, 99),
    }


@pytest.mark.parametrize("problem", ["invalid", "private", "secret", "ticket-deletion"])
@pytest.mark.parametrize("command", ["resolve", "keep-key"])
def test_any_unlisted_incoming_problem_blocks_choices(machines, monkeypatch, problem, command):
    # Fable B6: resolve only blocked "path"/"size", so an aborted check ("invalid") failed open.
    from test_step import ticket

    from orch_sync import incoming

    a, b, _ = both(machines)
    if command == "resolve":
        save(a, ART, b"base")
        success(a)
        success(b)
        save(a, ART, b"remote")
        save(b, ART, b"local")
    else:
        for root, tid in [(a, "t_first1"), (b, "t_later1")]:
            save(root, f"tickets/{tid}.json", ticket() | {"id": tid, "key": "DM1-13"})
    success(a)
    remote = run(b)["paused"]["remote_sha"]
    checked = incoming.Result(remote, [incoming.Problem("", problem, "refused")])
    monkeypatch.setattr(incoming, "check", lambda *a, **kw: checked)
    with pytest.raises(repo.Refused):
        if command == "resolve":
            pause.resolve(b, ART, "theirs", now=NOW)
        else:
            args = plain_args()
            pause.keep_key(b, "DM1-13", "t_first1", args, now=NOW)
    assert not cli.read(b, "choices")
    if command == "resolve":
        assert repo.safe(b, ART).read_bytes() == b"local"


@pytest.mark.parametrize(
    "problem",
    ["manifest", "commit", "path", "size", "private", "local-general", "counter-schema", "counter-deletion"],
)
def test_keep_key_rechecks_incoming_before_reading_tickets(machines, monkeypatch, problem):
    from test_step import ticket

    from orch_sync import incoming

    a, b, _ = both(machines)
    for root, tid in [(a, "t_first1"), (b, "t_later1")]:
        save(root, f"tickets/{tid}.json", ticket() | {"id": tid, "key": "DM1-13"})
    success(a)
    remote = run(b)["paused"]["remote_sha"]
    if problem == "manifest":
        step.write(b, "run/sync/theirs.json", step.encoded({"remote_sha": "stale"}))
    elif problem == "local-general":
        path = "tickets/t_later1.json"
        save(b, path, json.loads(repo.safe(b, path).read_bytes()) | {"general": True})
    else:
        checked = incoming.Result(
            "wrong" if problem == "commit" else remote,
            [
                incoming.Problem(
                    "ticket-counter.json" if problem.startswith("counter-") else "", problem, "refused"
                )
            ],
        )
        monkeypatch.setattr(incoming, "check", lambda *a, **kw: checked)
    before = repo.safe(b, "tickets/t_later1.json").read_bytes()
    args = plain_args()
    with pytest.raises(repo.Refused):
        pause.keep_key(b, "DM1-13", "t_first1", args, now=NOW)
    assert repo.safe(b, "tickets/t_later1.json").read_bytes() == before
    assert not repo.safe(b, "tickets/t_first1.json").exists()
    assert not cli.read(b, "choices")


@pytest.mark.parametrize(
    "files",
    [
        [],
        {"x": 1},
        {"tickets/t_abc123/artifacts/a.txt": "mine"},
        {"../x": {"keep": "mine"}},
        {"tickets/t_abc123/artifacts/a.txt": {"keep": 5}},
    ],
)
def test_a_malformed_choice_store_counts_for_nothing(machines, files):
    # A hand-written choices.json of any other shape is no choice: the step goes on as usual.
    a, b, _ = both(machines)
    remote = step.oid(b, "refs/remotes/origin/orch-state")
    step.write(b, "run/sync/choices.json", step.encoded({"remote_sha": remote, "files": files}))
    assert pause.choices(b, remote) == {}
    edit(a, title="Still merges")
    success(a)
    state = success(b)
    assert not state.get("last_error") and load(b)["title"] == "Still merges"


def _history_pause(root, remote):
    state = cli.read(root, "state")
    state["paused"] = plain_pause(
        root,
        {
            "files": [],
            "since": NOW,
            "remote_sha": remote,
            "kind": pause.HISTORY,
            "reason": "The two histories cannot be combined automatically",
        },
    )
    step.write(root, "run/sync/state.json", step.encoded(state))


def test_a_history_pause_has_a_row_and_clears_when_the_remote_changes(machines):
    # No file to choose: a Needs row whose way out is take-remote , and the pause stays
    # only while the remote is the commit it was about.
    from pathlib import Path

    a, b, bare = both(machines)
    edit(a, title="Remote title")
    success(a)
    tip = remote_sha(bare).decode()
    _history_pause(b, tip)
    rows = needs.rows(b)
    (row,) = [r for r in rows if r["kind"] == "sync:history"]
    assert row["cli"] == "orch sync take-remote" and row["tone"] == "warn"
    schema = json.loads((Path(__file__).resolve().parents[3] / "contracts/needs.schema.json").read_text())
    Draft202012Validator(schema).validate(rows)
    with pytest.raises(repo.Refused, match="not waiting"):
        pause.resolve(b, TICKET, "mine", now=NOW)
    assert run(b)["paused"]  # the same remote: it stays
    assert load(b)["title"] != "Remote title"
    edit(a, title="Later")
    success(a)
    state = run(b)  # the remote moved: look again
    assert not state.get("paused") and not state.get("last_error"), state
    assert load(b)["title"] == "Later"
    assert not [r for r in needs.rows(b) if r["kind"] == "sync:history"]


OLD_NAME = "tickets/t_abc123/artifacts/report.txt"
NEW_NAME = "tickets/t_abc123/artifacts/Report.txt"


def case_clash(machines):
    """The peer renamed report.txt to Report.txt (case only): B pauses, its file untouched (Fable A6/B13)."""
    a, b, bare = both(machines)
    save(a, OLD_NAME, b"the report")
    for i in range(9):  # so the deletion threshold does not hide the rename
        save(a, f"tickets/t_abc123/artifacts/other{i}.txt", b"other")
    success(a)
    success(b)
    repo.git(a, "mv", "-f", "--", OLD_NAME, NEW_NAME)
    tip = hostile(a, bare, ["commit", "-m", "case-only rename"])
    state = run(b)
    assert state["paused"]["files"] == [NEW_NAME]
    assert state["paused"]["case_names"] == {NEW_NAME: OLD_NAME}
    return a, b, bare, tip


def names(root):
    return sorted(
        p.name for p in (root / ".orch/tickets/t_abc123/artifacts").iterdir() if not p.name.startswith("o")
    )


def test_case_clash_needs_row_and_keep_is_refused(machines):
    _, b, _, _ = case_clash(machines)
    (row,) = [r for r in needs.rows(b) if r["kind"] == "sync:case"]
    assert row["answer"]["options"] == ["Keep my name", "Rename my file"]
    assert "--keep-local-name" in row["cli"] and "--rename-local" in row["cli"] and "git" not in row["text"]
    # keep mine/theirs would overwrite the other file on a disk that ignores case
    for keep in ("mine", "theirs"):
        with pytest.raises(repo.Refused, match="differ only in case"):
            pause.resolve(b, NEW_NAME, keep, now=NOW)
    assert names(b) in (["report.txt"], ["Report.txt"]) and b"the report" in [
        p.read_bytes() for p in (b / ".orch/tickets/t_abc123/artifacts").iterdir()
    ]


def test_case_clash_keep_local_name_asks_again_when_the_remote_changes(machines, monkeypatch):
    a, b, bare, _ = case_clash(machines)
    run(b)
    args = plain_args()
    save(a, NEW_NAME, b"the report, edited")
    repo.git(a, "add", "--", NEW_NAME)
    hostile(a, bare, ["commit", "-m", "edit"])
    result = pause.resolve_case(b, NEW_NAME, args, now=NOW)
    assert result["review_again"] and result["paused"]["case_names"] == {NEW_NAME: OLD_NAME}
    assert repo.safe(b, OLD_NAME).read_bytes() == b"the report"


def test_a_rename_record_whose_new_file_differs_counts_as_removal(machines):
    # A rename counts as a move only while the new file holds exactly the old bytes; otherwise the old file
    # is a removal and the deletion gate sees it (a record in .orch/run never hides a loss).
    _, b, bare = both(machines)
    folder = "tickets/t_abc123/artifacts"
    for i in range(9):
        save(b, f"{folder}/f{i}.txt", f"file {i}".encode())
    success(b)
    tip = remote_sha(bare)
    renamed = {}
    for i in range(9):
        old, new = f"{folder}/f{i}.txt", f"{folder}/g{i}.txt"
        (b / ".orch" / old).unlink()
        save(b, new, b"other bytes")
        renamed[old] = new
    step.write(b, "run/sync/renamed.json", step.encoded(renamed))
    state = run(b)
    assert state["paused"] and "Many files were removed (9)" in state["paused"]["reason"], state
    assert remote_sha(bare) == tip
    assert {f"{folder}/f{i}.txt" for i in range(9)} <= tracked(b)


def counter_jump(machines, hostile_value):
    a, b, bare = both(machines)
    save(b, "ticket-counter.json", {"last": 3})
    success(b)
    success(a)
    if hostile_value == "counter":
        save(a, "ticket-counter.json", {"last": 900_000_000})
    else:
        save(a, "tickets/t_far001.json", ticket() | {"id": "t_far001", "key": "AB-900000000"})
    repo.git(a, "add", "--", "ticket-counter.json", "tickets")
    tip = hostile(a, bare, ["commit", "-m", "jump"]).decode()
    state = run(b)
    assert state["paused"]["reason"] == pause.JUMP and state["paused"]["files"] == ["ticket-counter.json"]
    return a, b, tip


def test_a_refused_counter_choice_changes_nothing_and_can_be_made_again(machines, monkeypatch):
    # LOW-4: reading the reviewed numbers runs before anything is written; a refusal there leaves the pause.
    _, b, _tip = counter_jump(machines, "key")
    args = plain_args()

    def refused(*_):
        raise pause.Pause("Document has a problem: tickets/t_far001.json", [])

    with monkeypatch.context() as m:
        m.setattr(step, "top_number", refused)
        with pytest.raises(pause.Pause):
            pause.resolve(b, "ticket-counter.json", "mine", args, now=NOW)
    result = pause.resolve(b, "ticket-counter.json", "mine", args, now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result


def test_the_jump_row_says_the_far_tickets_arrive(machines):
    # LOW-5: "Keep mine" on a jump still lets the far-numbered tickets the person reviewed arrive.
    _, b, _ = counter_jump(machines, "key")
    row = next(r for r in needs.rows(b) if r.get("title") == "ticket-counter.json")
    assert "far numbers arrive" in row["text"] and len(row["text"]) <= 500


def test_missing_ticket_card_names_title_and_code(machines):
    a, _, _ = both(machines)
    save(a, TICKET, ticket(key="ORCH-7"))
    success(a)
    repo.safe(a, TICKET).unlink()
    success(a)
    (card,) = [r for r in needs.rows(a) if r["id"] == "sync:deleted:t_abc123"]
    assert "A task (ORCH-7)" in card["text"]
    assert ": ." not in card["text"]


def test_missing_ticket_cards_are_grouped_and_one_ok_clears_all(machines):
    a, _, _ = both(machines)
    other = "tickets/t_def456.json"
    save(a, other, {**ticket(), "id": "t_def456", "title": "Another"})
    success(a)
    for p in (TICKET, other):
        repo.safe(a, p).unlink()
    success(a)
    deleted = [r for r in needs.rows(a) if r["kind"] == "sync:deleted"]
    assert len(deleted) == 1
    assert deleted[0]["text"].startswith("2 ticket files were missing and are restored.")
    (ok,) = deleted[0]["actions"]
    assert ok["label"] == "OK, all" and ok["verb"] == "restored"
    assert cli.main(["--dir", str(a), "deleted", ok["target"], "--keep", "--json"]) == 0
    assert not [r for r in needs.rows(a) if r["kind"] == "sync:deleted"]


def test_ok_all_on_the_page_runs_plainly_with_no_confirm_step(machines):
    """e2e #16 (owner 16 Nov): the card's "OK, all" just closes the notes; the page's add-on action carries no
    review/confirm flag and the sync verb needs nothing more."""
    from orch_sync import act as sync_act

    a, _, _ = both(machines)
    other = "tickets/t_def456.json"
    save(a, other, {**ticket(), "id": "t_def456", "title": "Another"})
    success(a)
    for p in (TICKET, other):
        repo.safe(a, p).unlink()
    success(a)
    (card,) = [r for r in needs.rows(a) if r["kind"] == "sync:deleted"]
    (ok,) = card["actions"]
    assert not {"review", "sign", "op"} & set(ok)
    out = sync_act.act(a, {}, SimpleNamespace(verb=ok["verb"], target=ok["target"], value=None, by=None))
    assert out["text"] == "Done."
    assert not [r for r in needs.rows(a) if r["kind"] == "sync:deleted"]


SECRET = b"orp_" + b"a" * 30


def test_leave_out_keeps_the_file_here_bound_to_its_bytes(root):
    from test_step import configure

    from orch_sync import act

    configure(root)
    save(root)
    name = "tickets/t_abc123/artifacts/Zugang Buero (alt).txt"  # spaces and brackets in the name
    save(root, name, SECRET)
    assert run(root)["paused"]["files"] == [name]
    with pytest.raises(repo.Refused, match="not waiting"):
        pause.leave_out(root, TICKET, plain_args())
    result = pause.leave_out(root, name, plain_args(), now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert name not in tracked(root) and repo.safe(root, name).read_bytes() == SECRET  # here only
    assert pause.left_out_names(root) == [name]
    assert {"name": "Zugang Buero (alt).txt", "why": act.SECRET_WHY} in act._not_synced(root, {})
    assert not success(root).get("paused")  # the same bytes stay left out
    save(root, name, SECRET + b" changed")
    assert run(root)["paused"]["files"] == [name]  # other bytes: asked again
    assert pause.left_out_names(root) == [name]  # the record names the old bytes only


def test_leave_out_is_only_for_a_file_of_a_ticket(root):
    from test_step import configure

    configure(root)
    save(root, value=ticket(note=SECRET.decode()))
    assert run(root)["paused"]["files"] == [TICKET]
    with pytest.raises(repo.Refused, match="Only a file of a ticket"):
        pause.leave_out(root, TICKET, plain_args(), now=NOW)
    assert run(root)["paused"]["files"] == [TICKET]  # nothing changed: still paused


@pytest.mark.parametrize(
    "entries", [{}, {"x": "y"}, {"a": {"sha256": 5}}, {"a": {"sha256": "h", "kind": "file"}}]
)
def test_left_out_names_ignore_records_of_any_other_shape(root, entries):
    step.write(root, "run/sync/left-out.json", step.encoded(entries))
    assert pause.left_out_names(root) == []


def test_case_clash_rename_mine_lets_both_arrive(machines):
    _, b, _, _ = case_clash(machines)
    new = "Report (mine v2).txt"
    result = pause.resolve_case(b, NEW_NAME, plain_args(), rename=new, now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert names(b) == sorted(["Report.txt", new])
    assert repo.safe(b, f"tickets/t_abc123/artifacts/{new}").read_bytes() == b"the report"
    assert {NEW_NAME, f"tickets/t_abc123/artifacts/{new}"} <= tracked(b)


@pytest.fixture
def git_finds_renames(monkeypatch):
    """git before 2.48 (Debian 13: 2.47) ignores merge.renames=false in merge-tree: the same result here by
    turning the setting on for the merge."""
    real = repo.git

    def git(root, *args, **kw):
        if "merge-tree" in args:
            args = tuple("merge.renames=true" if a == "merge.renames=false" else a for a in args)
        return real(root, *args, **kw)

    monkeypatch.setattr(repo, "git", git)


def test_case_clash_rename_mine_with_a_git_that_finds_renames(machines, git_finds_renames):
    """ORCH-2321: git 2.47 reports both sides' rename of one file as a conflict; sync drops it itself."""
    test_case_clash_rename_mine_lets_both_arrive(machines)


def test_only_rename_conflicts_are_dropped():
    """ORCH-2321, git 2.47's own output for the case above: one side per path, and the tree is already right.
    A path the tree does not prove (changed content, a folder in the way) and a real conflict stay."""
    f, g = ("100644", "e5abaf9"), ("100644", "0000bad")
    mine, theirs_name, old = "t/Report (mine v2).txt", "t/Report.txt", "t/report.txt"
    conflicts = {mine: {2: f}, theirs_name: {3: f}, old: {1: f}}
    merged = {mine: f, theirs_name: f}
    assert step.beyond_renames(conflicts, merged, {mine: f}, {theirs_name: f}) == []
    assert step.beyond_renames(conflicts, {**merged, mine: g}, {mine: f}, {theirs_name: f}) == [mine]
    assert step.beyond_renames(conflicts, {**merged, old: f}, {mine: f}, {theirs_name: f}) == [old]
    assert step.beyond_renames({mine: {3: f}}, {}, {}, {mine: f}) == [mine]  # a folder took the name
    both_sides = {"t/a.txt": {1: f, 2: g, 3: f}, "t/b.txt": {2: f, 3: g}}
    assert step.beyond_renames(both_sides, {"t/a.txt": g, "t/b.txt": f}, {}, {}) == ["t/a.txt", "t/b.txt"]


@pytest.mark.parametrize(
    "name, why",
    [
        ("", "without folders"),
        (" padded.txt", "without folders"),
        ("sub/x.txt", "without folders"),
        ("sub\\x.txt", "without folders"),
        ("Grüße?.txt", "cannot be synced"),
        ("CON.txt", "cannot be synced"),
        ("key.pem", "cannot be synced"),
        ("OTHER1.TXT", "already there"),
    ],
)
def test_case_clash_rename_refuses_a_name_that_cannot_work(machines, name, why):
    _, b, _, _ = case_clash(machines)
    before = names(b)
    with pytest.raises(repo.Refused, match=why):
        pause.resolve_case(b, NEW_NAME, plain_args(), rename=name, now=NOW)
    assert names(b) == before and run(b)["paused"]["files"] == [NEW_NAME]


def test_case_clash_keep_my_name_ends_the_pause(machines):
    _, b, _, _ = case_clash(machines)
    result = pause.resolve_case(b, NEW_NAME, plain_args(), now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert repo.safe(b, OLD_NAME).read_bytes() == b"the report"
    assert not run(b).get("paused")  # the same remote: the choice holds
    with pytest.raises(repo.Refused, match="no name clash"):
        pause.resolve_case(b, NEW_NAME, plain_args(), now=NOW)


def test_an_allowed_deletion_keeps_later_left_out_files_out(root):
    """ORCH-3833: the allowed deletion of t_abc123 must not forget the 'leave it out' of a later path, and the
    deletion record is spent only when the step really goes through."""
    from test_step import configure

    from orch_sync import records

    configure(root)
    save(root)
    other = "tickets/t_def456.json"
    save(root, other, {**ticket(), "id": "t_def456"})
    for n in range(6):  # enough files that one ticket deletion is no mass removal
        save(root, f"tickets/t_def456/artifacts/n{n}.txt", b"plain")
    secret = "tickets/t_def456/artifacts/zz key.txt"
    save(root, secret, SECRET)
    assert run(root)["paused"]["files"] == [secret]
    pause.leave_out(root, secret, plain_args(), now=NOW)
    assert not success(root).get("paused")
    held = step.entries(root, "HEAD")[TICKET][1]
    entry = records.make(root, "delete", f"t_abc123:{held}", {"ticket": "t_abc123", "blob": held})
    step.write(root, "run/sync/allow-delete.json", step.encoded({"t_abc123": entry}))
    repo.safe(root, TICKET).unlink()
    result = run(root)
    assert not result.get("paused") and not result.get("last_error"), result
    assert TICKET not in tracked(root) and not repo.safe(root, TICKET).exists()
    assert secret not in tracked(root) and repo.safe(root, secret).read_bytes() == SECRET
    assert cli.read(root, "allow-delete") == {}


def test_an_allowed_deletion_stays_when_the_step_pauses(root):
    """ORCH-3833: a pause later in the same pass keeps the person's deletion record for the next pass."""
    from test_step import configure

    from orch_sync import records

    configure(root)
    save(root)
    other = "tickets/t_def456.json"
    save(root, other, {**ticket(), "id": "t_def456"})
    for n in range(6):
        save(root, f"tickets/t_def456/artifacts/n{n}.txt", b"plain")
    success(root)
    held = step.entries(root, "HEAD")[TICKET][1]
    entry = records.make(root, "delete", f"t_abc123:{held}", {"ticket": "t_abc123", "blob": held})
    step.write(root, "run/sync/allow-delete.json", step.encoded({"t_abc123": entry}))
    repo.safe(root, TICKET).unlink()
    secret = "tickets/t_def456/artifacts/zz key.txt"
    save(root, secret, SECRET)
    assert run(root)["paused"]["files"] == [secret]
    assert "t_abc123" in cli.read(root, "allow-delete")  # not spent: the step did not go through


@pytest.mark.parametrize("stray", ["README.md", "tickets/x.txt"])
def test_a_pause_with_no_file_to_choose_clears_when_the_remote_changes(machines, stray):
    """ORCH-3830: a remote file orch does not accept pauses with no file to choose; once the stray file is gone
    from the remote (the remote moved), sync looks again instead of staying paused for good."""
    a, b, bare = both(machines)
    save(a, stray, b"not an orch file")
    repo.git(a, "add", "-f", "--", stray)
    tip = hostile(a, bare, ["commit", "-m", "stray file"]).decode()
    paused = run(b)["paused"]
    assert paused and paused["files"] == [] and paused["remote_sha"] == tip, paused
    assert run(b)["paused"]  # the same remote: it stays
    repo.git(a, "rm", "--cached", "-q", "--", stray)
    edit(a, title="After the clean-up")
    repo.git(a, "add", "--", TICKET)
    hostile(a, bare, ["commit", "-m", "remove the stray file"])
    state = run(b)
    assert not state.get("paused") and not state.get("last_error"), state
    assert load(b)["title"] == "After the clean-up"


def test_delete_them_takes_the_other_computers_removal(machines):
    # ORCH-3836: many files removed on the other computer paused here and both choices kept them; Delete them
    # applies the removal here, and the removal reaches the remote too.
    a, b, bare = both(machines)
    folder = "tickets/t_abc123/artifacts"
    files = [f"{folder}/f{i}.txt" for i in range(8)]
    for path in files:
        save(a, path, b"shared")
    success(a)
    success(b)
    for path in files[:6]:
        (a / ".orch" / path).unlink()
    assert run(a)["paused"]
    assert not pause.delete_them(a, files[0], now=NOW).get("paused")
    assert not any(p in step.entries(a, remote_sha(bare).decode()) for p in files[:6])
    state = run(b)
    assert state["paused"] and state["paused"]["reason"].startswith(pause.MANY), state
    assert all(repo.safe(b, p).exists() for p in files[:6])
    result = pause.delete_them(b, files[0], now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert not any(repo.safe(b, p).exists() for p in files[:6])
    assert all(repo.safe(b, p).exists() for p in files[6:])
    success(a)
    success(b)


def test_keep_mine_never_sends_a_file_from_this_mac(machines):
    """mac.md §2.1: a choice puts the bytes into the synced copy itself, so it asks too."""
    from orch import macheld

    a, b, bare = both(machines)
    save(a, ART, b"base")
    success(a)
    success(b)
    save(a, ART, b"remote")
    save(b, ART, b"from the mac")
    success(a)
    assert run(b)["paused"]["files"] == [ART]
    macheld.add(b, b"from the mac", "x")
    tip = remote_sha(bare)
    with pytest.raises(repo.Refused, match="came from your Mac"):
        pause.resolve(b, ART, "mine", now=NOW)
    assert remote_sha(bare) == tip and repo.safe(b, ART).read_bytes() == b"from the mac"
    result = pause.resolve(b, ART, "theirs", now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert repo.safe(b, ART).read_bytes() == b"remote"
    kept = [p for p in repo.safe(b, ART).parent.iterdir() if p.read_bytes() == b"from the mac"]
    assert len(kept) == 1 and not any("(mine" in p for p in tracked(b))  # kept here, not synced


@pytest.mark.parametrize("keep", ["mine", "theirs"])
def test_a_mac_file_the_other_computer_removed_is_not_sent_again(machines, keep):
    from orch import macheld

    a, b, bare = both(machines)
    save(a, ART, b"from the mac")
    success(a)
    success(b)
    names = [f"tickets/t_abc123/artifacts/x{n}.txt" for n in range(5)]
    for name in names:
        save(a, name, b"more")
    success(a)
    success(b)
    repo.git(a, "rm", "--", ART, *names)
    hostile(a, bare, ["commit", "-m", "remove"])
    assert ART in run(b)["paused"]["files"]
    macheld.add(b, b"from the mac", "x")
    with pytest.raises(repo.Refused, match="give yours another name"):
        pause.resolve(b, ART, keep, now=NOW)
    assert repo.safe(b, ART).read_bytes() == b"from the mac"


def test_a_mac_file_never_blocks_a_synced_file_of_the_same_name(machines):
    from orch import macheld

    a, b, _bare = both(machines)
    macheld.add(b, b"from the mac", "x")
    save(b, ART, b"from the mac")
    save(a, ART, b"remote")
    success(a)
    result = run(b)
    assert not result.get("paused") and not result.get("last_error"), result
    assert repo.safe(b, ART).read_bytes() == b"from the mac"
    assert any("kept as it is" in s for s in result["skipped"]), result
