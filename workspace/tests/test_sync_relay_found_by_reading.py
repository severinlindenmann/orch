"""ORCH-5037: six bugs of the sync step's write hold (syncgate) and the relay client found by reading, one
test each (each failed on develop before its fix)."""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from test_relay_client import PEER, connect

from orch import procs, relay, relay_view, secretscan, syncgate
from orch.errors import Refused


def _days_ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _refuse(status: int):
    def post(*_a):
        e = Refused("That workspace is not on your list.")
        e.status = status
        raise e

    return post


def _away(*_a):
    e = Refused("The relay can't be reached right now.")
    e.status = None
    raise e


# 1. syncgate: the sync add-on's own process counts as orch ----------------------------------


@pytest.mark.parametrize(
    ("cmd", "want"),
    [
        ("/x/.venv/bin/python -P -m orch_sync step", True),  # addons.command: how every add-on starts
        ("/x/.venv/bin/python /x/.venv/bin/orch-sync serve", True),  # its script
        ("C:\\x\\Scripts\\orch-sync.exe step", True),
        ("python -m orchestra.run", False),
        ("python -m torch_sync", False),
        ("/usr/bin/orchard --serve", False),
    ],
)
def test_an_add_on_of_orch_counts_as_orch(cmd, want):
    assert syncgate._cmd_is_orch(cmd) is want


@pytest.mark.skipif(os.name == "nt", reason="Windows reads no command line: every live holder counts")
def test_the_hold_of_a_running_sync_add_on_is_live(tmp_path):
    """The sync step holds the write hold from the add-on's process (`python -P -m orch_sync`). Its hold was
    judged left behind, so other writers went on writing into the merge."""
    pkg = tmp_path / "lib" / "orch_sync"
    pkg.mkdir(parents=True)
    (pkg / "__main__.py").write_text("import time\nprint('up', flush=True)\ntime.sleep(60)\n")
    root = tmp_path / "ws"
    p = subprocess.Popen(
        [sys.executable, "-P", "-m", "orch_sync", "step"],
        env={**os.environ, "PYTHONPATH": str(tmp_path / "lib")},
        stdout=subprocess.PIPE,
    )
    try:
        assert p.stdout.readline().strip() == b"up"
        start = procs.pid_started(p.pid)
        held = syncgate.lock_path(root).with_suffix("")  # the hold's file: its lock's name without .lock
        held.parent.mkdir(parents=True)
        held.write_text(json.dumps({"pid": p.pid, "start_time": start, "step_id": "s1"}))
        step = syncgate.step_path(root, "s1")
        step.parent.mkdir(parents=True)
        step.write_text(json.dumps({"pid": p.pid, "step_id": "s1"}))
        assert syncgate.live_holder(root) is not None
        assert syncgate.clear_stale(root) is False and held.exists()
    finally:
        p.kill()
        p.wait()
        p.stdout.close()


# 2. the arrivals journal after a line cut off by a crash -----------------------------------------


def test_an_arrival_after_a_cut_off_line_is_still_journaled(proj):
    p = proj / ".orch" / "inbox" / "arrivals.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    whole = json.dumps({"seq": 1, "id": "m_text000000000001"})
    p.write_text(whole + "\n" + '{"seq": 2, "id": "m_te')  # the write of line 2 was cut off
    relay._journal(proj, [{"id": "m_text000000000003", "type": "text", "from": PEER}])
    rows = relay._read_arrivals(proj)
    assert [r["id"] for r in rows] == ["m_text000000000001", "m_text000000000003"]
    relay._journal(proj, [{"id": "m_text000000000004", "type": "text", "from": PEER}])
    assert [r["seq"] for r in relay._read_arrivals(proj)] == [1, 2, 3]
    assert p.read_text().count("\n\n") == 0  # a whole last line gets no empty line after it


# 3. a waiting message when the secret check itself could not run ---------------------------------


def test_a_check_that_could_not_run_keeps_the_waiting_message(proj, run, rel, monkeypatch):
    connect(run, rel)
    monkeypatch.setattr(relay, "_post_message", _away)
    out = relay._message(proj, PEER, "text", {"text": "the numbers for March"})
    path = proj / ".orch" / "outbox" / f"{out['id']}.json"
    assert out["sent"] is False and path.exists()
    monkeypatch.undo()
    real = secretscan.find

    def broken(*_a, **_k):
        raise OSError("the scan cannot run")

    monkeypatch.setattr(secretscan, "find", broken)
    res = relay.resend_outbox(proj)
    assert res["waiting"] == [out["id"]] and not res["failed"], res
    assert path.exists() and out["id"] not in relay.not_sent(proj)
    monkeypatch.setattr(secretscan, "find", real)
    assert relay.resend_outbox(proj)["sent"] == [out["id"]]  # the next try sends it
    assert [m["id"] for m in rel.sent if m["type"] == "text"] == [out["id"]]


def test_a_check_that_never_runs_does_not_keep_a_message_for_ever(proj, run, rel, monkeypatch):
    connect(run, rel)
    monkeypatch.setattr(relay, "_post_message", _away)
    out = relay._message(proj, PEER, "text", {"text": "the numbers for March"})
    path = proj / ".orch" / "outbox" / f"{out['id']}.json"
    old = time.time() - relay.UNCHECKED_KEEP - 60
    os.utime(path, (old, old))

    def broken(*_a, **_k):
        raise OSError("the scan cannot run")

    monkeypatch.setattr(secretscan, "find", broken)
    res = relay.resend_outbox(proj)
    assert [f["id"] for f in res["failed"]] == [out["id"]] and not path.exists()
    assert out["id"] in relay.not_sent(proj)


def test_a_found_secret_is_still_dropped_from_the_outbox(proj, run, rel):
    """The other side of 3: only "could not check" waits; a hit is removed from disk as before."""
    connect(run, rel)
    mid = "m_" + "a" * 16
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0" * 2
    ob = proj / ".orch" / "outbox"
    ob.mkdir(parents=True, exist_ok=True)
    msg = {"id": mid, "from": relay._cfg(proj)["workspace"], "to": PEER, "type": "text"}
    (ob / f"{mid}.json").write_text(json.dumps({**msg, "body": {"text": f"key {token[:40]}"}}))
    res = relay.resend_outbox(proj)
    assert [f["id"] for f in res["failed"]] == [mid] and not (ob / f"{mid}.json").exists()


# 4. two refreshes at once ------------------------------------------------------------------------


def test_two_refreshes_at_once_do_not_remove_each_others_files(proj, run, rel, monkeypatch):
    """Every command that pulls the inbox acts on the same refresh-hint. Both staged in .orch/tmp-refresh:
    the second removed what the first had staged, and the first then failed (or installed the other's)."""
    connect(run, rel)
    real = relay._commit
    errors: list[BaseException] = []
    second_done = threading.Event()
    threads = []

    def second():
        try:
            relay.refresh(proj)
        except BaseException as e:  # noqa: BLE001 - the test shows it
            errors.append(e)
        finally:
            second_done.set()

    def commit(root, stage, *a):
        if not threads:  # the first refresh has staged its files: now a second one starts
            threads.append(threading.Thread(target=second))
            threads[0].start()
            second_done.wait(1.0)  # before the fix it ran through here; now it waits for this one
        return real(root, stage, *a)

    monkeypatch.setattr(relay, "_commit", commit)
    line = relay.refresh(proj)
    threads[0].join(30)
    assert "Updated workspaces.json" in line and not errors, errors
    assert second_done.is_set() and not (proj / ".orch" / "tmp-refresh").exists()
    assert not (proj / ".orch" / "run" / "refresh.lock").exists()


def test_a_refresh_that_cannot_get_its_turn_says_so(proj, run, rel, monkeypatch):
    connect(run, rel)
    monkeypatch.setattr(relay, "REFRESH_WAIT", 0.1)
    with relay.locked(proj, name="run/refresh.lock"), pytest.raises(Refused, match="Another refresh"):
        relay.refresh(proj)


# 5. a message the relay refused is "Not sent", never a missing answer ----------------------------


def test_a_refused_message_is_not_asked_about_as_a_missing_answer(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid = new_ticket("Numbers for March")
    monkeypatch.setattr(relay, "_post_message", _refuse(403))
    with pytest.raises(Refused, match="not on your list"):
        relay._message(
            proj, PEER, "text", {"text": "Can you send them?"}, ticket=tid, created_at=_days_ago(4)
        )
    line = relay_view._sent(proj)[-1]
    assert line["ticket"] == tid and line.get("watch") is True  # the sent log has its line
    assert "not on your list" in relay.not_sent(proj)[line["id"]]
    assert relay.no_answer(proj) == []
    assert relay.ask_no_answer(proj) == []


def test_a_message_dropped_by_the_flush_is_not_asked_about_either(proj, run, rel, new_ticket, monkeypatch):
    connect(run, rel)
    tid = new_ticket("Numbers for March")
    monkeypatch.setattr(relay, "_post_message", _away)
    out = relay._message(
        proj, PEER, "text", {"text": "Can you send them?"}, ticket=tid, created_at=_days_ago(4)
    )
    assert out["sent"] is False
    monkeypatch.setattr(relay, "_post_message", _refuse(403))
    assert [d["id"] for d in relay.resend_outbox(proj)["dropped"]] == [out["id"]]
    assert relay.no_answer(proj) == []


def test_a_sent_message_without_an_answer_is_still_asked_about(proj, run, rel, new_ticket):
    """The other side of 5: one that went out is asked about as before."""
    connect(run, rel)
    tid = new_ticket("Numbers for March")
    out = relay._message(
        proj, PEER, "text", {"text": "Can you send them?"}, ticket=tid, created_at=_days_ago(4)
    )
    assert out["sent"] is True
    assert [e["id"] for e in relay.no_answer(proj)] == [out["id"]]


# 6. an outbox file left empty by a cut-off write -------------------------------------------------


def test_a_cut_off_outbox_file_no_longer_holds_its_id_for_ever(proj, run, rel):
    connect(run, rel)
    mid = "m_" + "c" * 16
    ob = proj / ".orch" / "outbox"
    ob.mkdir(parents=True, exist_ok=True)
    (ob / f"{mid}.json").write_bytes(b"")  # the write was cut off: created, nothing in it
    old = time.time() - 60
    os.utime(ob / f"{mid}.json", (old, old))
    assert relay.resend_outbox(proj)["sent"] == []  # the flush skips what is no message
    out = relay._message(proj, PEER, "text", {"text": "the result"}, mid=mid)
    assert out["sent"] is True and not (ob / f"{mid}.json").exists()
    assert [m["id"] for m in rel.sent if m["type"] == "text"] == [mid]


def test_a_cut_off_outbox_file_waits_with_its_bytes_while_the_relay_is_away(proj, run, rel, monkeypatch):
    connect(run, rel)
    mid = "m_" + "d" * 16
    ob = proj / ".orch" / "outbox"
    ob.mkdir(parents=True, exist_ok=True)
    (ob / f"{mid}.json").write_bytes(b'{"id": "m_dd')
    old = time.time() - 60
    os.utime(ob / f"{mid}.json", (old, old))
    monkeypatch.setattr(relay, "_post_message", _away)
    assert relay._message(proj, PEER, "text", {"text": "the result"}, mid=mid)["sent"] is False
    monkeypatch.undo()
    assert relay.resend_outbox(proj)["sent"] == [mid]


def test_an_outbox_file_being_written_right_now_is_left_alone(proj, run, rel):
    connect(run, rel)
    mid = "m_" + "e" * 16
    ob = proj / ".orch" / "outbox"
    ob.mkdir(parents=True, exist_ok=True)
    (ob / f"{mid}.json").write_bytes(b"")  # another command made it a moment ago and writes it now
    out = relay._message(proj, PEER, "text", {"text": "the result"}, mid=mid)
    assert out["sent"] is False and (ob / f"{mid}.json").read_bytes() == b""
    assert not [m for m in rel.sent if m["type"] == "text"]
