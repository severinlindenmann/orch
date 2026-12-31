"""settings.json is plain JSON any process can write: remote mode uses its address only when it matches the
record the person's set-remote / use-public choice wrote (cli.approve_address). Else no network call at all."""

import hashlib
import json
import subprocess

import pytest
from test_repo import recorded
from test_step import NOW, configure, run, save, set_remote, success

from orch_sync import act, cli, needs, repo, step

NETWORK = {"push", "fetch", "ls-remote", "clone"}


@pytest.fixture
def preview(monkeypatch):
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")


def bare(tmp_path, name="remote.git"):
    path = tmp_path / name
    subprocess.run(["git", "init", "--bare", str(path)], capture_output=True, check=True)
    return path


def has_state(path):
    return (
        subprocess.run(
            ["git", "--git-dir", str(path), "rev-parse", "--verify", "-q", "orch-state"],
            check=False,
            capture_output=True,
        ).returncode
        == 0
    )


def plant(root, **values):
    """What an agent can do: write settings.json directly."""
    p = root / ".orch/run/sync/settings.json"
    old = json.loads(p.read_text()) if p.exists() else {"kind": "private", "interval": 15}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(old | values))


def address_rows(root):
    return [r for r in needs.rows(root) if r["kind"] == "sync:address"]


def refused(root, monkeypatch, *remotes):
    """A sync step makes no network call, says why in plain words and shows a Needs row."""
    calls = recorded(monkeypatch, fake_network=False)
    state = run(root)
    assert (
        state["last_error"]
        == cli.UNCONFIRMED
        == (
            "Backup found an address you did not choose and did not use it. Choose where to back up in Settings."
        )
    )
    assert not [c for c, _ in calls if NETWORK & set(c)]
    assert not any(has_state(r) for r in remotes)
    assert json.loads((root / ".orch/run/sync/state.json").read_text())["last_error"] == cli.UNCONFIRMED
    rows = address_rows(root)
    assert len(rows) == 1 and rows[0]["text"] == cli.UNCONFIRMED and rows[0]["tone"] == "warn"
    assert act.status(root, cli.DEFAULTS | cli.read(root, "settings"))["last_error"] == cli.UNCONFIRMED


def test_planted_remote_without_a_record_makes_no_network_call(root, tmp_path, monkeypatch, preview):
    remote = bare(tmp_path)
    configure(root)  # local sync, no address chosen
    save(root)
    success(root)
    plant(root, mode="remote", remote=str(remote))
    assert not (root / ".orch" / cli.ADDRESS).exists()
    refused(root, monkeypatch, remote)


def test_a_record_for_another_address_is_refused(root, tmp_path, monkeypatch, preview):
    a, b = bare(tmp_path, "a.git"), bare(tmp_path, "b.git")
    assert set_remote(root, a) == 0  # the person chose A
    save(root)
    plant(root, remote=str(b))  # settings.json now says B
    refused(root, monkeypatch, a, b)


@pytest.mark.parametrize("tamper", ["other-hash", "no-hash", "not-json", "list"])
def test_a_tampered_record_is_refused(root, tmp_path, monkeypatch, preview, tamper):
    remote = bare(tmp_path)
    assert set_remote(root, remote) == 0
    save(root)
    p = root / ".orch" / cli.ADDRESS
    record = json.loads(p.read_text())
    assert set(record) == {"sha256"}  # a plain record: no mac, no counter
    if tamper == "other-hash":
        record["sha256"] = "0" * 64
    elif tamper == "no-hash":
        del record["sha256"]
    p.write_text("{" if tamper == "not-json" else json.dumps([record] if tamper == "list" else record))
    refused(root, monkeypatch, remote)


def test_an_old_record_with_mac_and_counter_still_confirms(root, tmp_path, preview):
    remote = bare(tmp_path)
    assert set_remote(root, remote) == 0
    p = root / ".orch" / cli.ADDRESS
    p.write_text(json.dumps({**json.loads(p.read_text()), "counter": 3, "mac": "A" * 43}))
    assert cli.address_confirmed(root, str(remote))


def test_the_choice_syncs(root, tmp_path, monkeypatch, preview):
    remote = bare(tmp_path)
    assert set_remote(root, remote) == 0
    record = json.loads((root / ".orch" / cli.ADDRESS).read_text())
    assert record["sha256"] == hashlib.sha256(str(remote).encode()).hexdigest()
    assert cli.address_confirmed(root, str(remote))
    save(root)
    success(root)
    assert has_state(remote)
    assert address_rows(root) == []
    # how often keeps the confirmation
    assert cli.main(["--dir", str(root), "set", "--interval", "5"]) == 0
    success(root)
    assert address_rows(root) == []


def test_choosing_the_planted_address_again_then_syncs(root, tmp_path, monkeypatch, preview):
    remote = bare(tmp_path)
    configure(root)
    save(root)
    plant(root, mode="remote", remote=str(remote))
    assert not cli.address_confirmed(root, str(remote))  # the planted address is not the person's choice
    assert set_remote(root, remote) == 0
    assert cli.address_confirmed(root, str(remote))
    success(root)
    assert has_state(remote) and address_rows(root) == []


def test_local_and_off_need_no_record(root, preview):
    configure(root)
    save(root)
    assert success(root)["last_ok"] == NOW
    assert address_rows(root) == []
    assert cli.main(["--dir", str(root), "set", "--mode", "off"]) == 0
    assert run(root)["last_error"] is None and address_rows(root) == []


def test_a_history_pause_looks_at_a_planted_address_never(root, tmp_path, monkeypatch, preview):
    # the history pause's own fetch (does the remote still hold the commit?) asks first too
    a, b = bare(tmp_path, "a.git"), bare(tmp_path, "b.git")
    assert set_remote(root, a) == 0
    save(root)
    success(root)
    plant(root, remote=str(b))
    calls = recorded(monkeypatch, fake_network=False)
    assert step._remote_moved(root, {"remote_sha": "0" * 40}, True) is False
    assert not [c for c, _ in calls if NETWORK & set(c)]
    assert repo.git(root, "config", "remote.origin.url").stdout.decode().strip() == str(
        a
    )  # never pointed at B
    plant(root, remote=str(a))  # the confirmed address: it looks
    assert step._remote_moved(root, {"remote_sha": "0" * 40}, True) is True
    assert [c for c, _ in calls if NETWORK & set(c)]


@pytest.mark.parametrize("left", ["local", "off"])
def test_leaving_remote_removes_the_address_record(root, tmp_path, monkeypatch, preview, left):
    """The person chose A, then left remote; planting mode=remote with A again can't reuse that choice."""
    remote = bare(tmp_path)
    assert set_remote(root, remote) == 0
    save(root)
    assert cli.main(["--dir", str(root), "set", "--mode", left]) == 0
    assert not (root / ".orch" / cli.ADDRESS).exists()
    plant(root, mode="remote", remote=str(remote))
    if left == "off":
        repo.ensure(root)
    refused(root, monkeypatch, remote)


def test_an_unconfirmed_address_is_never_shown_as_the_persons(root, tmp_path, preview):
    """M-B: the card never pre-fills or names a planted address; it says it was not chosen."""
    remote = bare(tmp_path)
    configure(root)
    plant(root, mode="remote", remote=str(remote))
    st = act.status(root, cli.DEFAULTS | cli.read(root, "settings"))
    assert st["remote"] is None and st["confirmed"] is False and st["unconfirmed"] is True
    assert set_remote(root, remote) == 0
    st = act.status(root, cli.DEFAULTS | cli.read(root, "settings"))
    assert (
        st["remote"] == cli.safe_address(str(remote))
        and st["confirmed"] is True
        and st["unconfirmed"] is False
    )


def test_moving_to_local_is_no_false_alarm(root, tmp_path, preview):
    """N-3: a person who chose an address and moved to local is not told about an address they did not choose."""
    remote = bare(tmp_path)
    assert set_remote(root, remote) == 0
    assert cli.main(["--dir", str(root), "set", "--mode", "local"]) == 0
    st = act.status(root, cli.DEFAULTS | cli.read(root, "settings"))
    assert st["unconfirmed"] is False and st["remote"] is None


def test_a_planted_folder_at_the_record_is_an_error_and_sync_stops(root, tmp_path, preview):
    assert set_remote(root, bare(tmp_path)) == 0
    record = root / ".orch" / cli.ADDRESS
    record.unlink()
    record.mkdir()
    assert cli.main(["--dir", str(root), "set", "--mode", "local"]) != 0
    assert cli.read(root, "settings")["mode"] == "local"  # stopped using the address before the error


def change_rows(root):
    return [r for r in needs.rows(root) if r["kind"] == "sync:address-change"]


def test_a_changed_address_is_shown_with_undo_and_keep(root, tmp_path, monkeypatch, preview):
    """#941: an agent moves sync to another address; the person sees old and new, and Undo brings the old back."""
    a, b = bare(tmp_path, "a.git"), bare(tmp_path, "b.git")
    assert set_remote(root, a) == 0
    assert not change_rows(root)  # the first choice is not a change
    monkeypatch.setenv("ORCH_AGENT", "codex")
    assert set_remote(root, b) == 0
    monkeypatch.delenv("ORCH_AGENT")
    [r] = change_rows(root)
    assert r["text"].startswith(cli.address_change_text({"old": str(a), "new": str(b)}))
    assert [x["label"] for x in r["actions"]] == ["Undo", "Keep"]
    settings = cli.DEFAULTS | cli.read(root, "settings")
    assert cli.status_result(root, settings)["address_change"]["old"] == cli.safe_address(str(a))
    assert "agent:codex changed where sync sends to" in json.dumps(cli.read(root, "history"))
    assert "agent:codex" in r["text"]
    success(root)  # sync keeps working meanwhile
    out = act.act(root, settings, type("A", (), {"verb": "undo-address", "target": "remote", "by": None})())
    assert out["remote"] == cli.safe_address(str(a))
    settings = cli.DEFAULTS | cli.read(root, "settings")
    assert settings["remote"] == str(a) and cli.address_confirmed(root, str(a))
    assert not cli.address_confirmed(root, str(b)) and not change_rows(root)


def test_keep_clears_the_change_and_a_second_change_keeps_the_first_address(root, tmp_path, preview):
    a, b, c = (bare(tmp_path, f"{n}.git") for n in "abc")
    assert set_remote(root, a) == 0
    assert set_remote(root, b) == 0
    assert set_remote(root, c) == 0
    assert cli.address_change(root)["old"] == str(a)  # C, was A
    assert set_remote(root, a) == 0 and cli.address_change(root) is None  # back to A: nothing changed
    assert set_remote(root, b) == 0
    assert cli.main(["--dir", str(root), "address", "keep"]) == 0
    assert cli.address_change(root) is None
    assert (cli.DEFAULTS | cli.read(root, "settings"))["remote"] == str(b)
    assert cli.main(["--dir", str(root), "address", "undo"]) != 0  # nothing waits any more


def test_leaving_remote_drops_the_change(root, tmp_path, preview):
    a, b = bare(tmp_path, "a.git"), bare(tmp_path, "b.git")
    assert set_remote(root, a) == 0
    assert set_remote(root, b) == 0
    assert cli.main(["--dir", str(root), "set", "--mode", "local"]) == 0
    assert cli.address_change(root) is None
