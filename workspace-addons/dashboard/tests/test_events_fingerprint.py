"""The revision watcher's look at the files (ORCH-522): what counts as a change, and what a page request costs."""

import json
import os
import time

from orch_dashboard.events import FULL_MOST, Revisions


def _ws(tmp_path):
    for d in ("tickets", "chat/dm", "inbox", "run/tickets", "run/needs-cache"):
        (tmp_path / ".orch" / d).mkdir(parents=True, exist_ok=True)
    (tmp_path / ".orch" / "tickets" / "t_aaaaaa.json").write_text('{"id": "t_aaaaaa"}')
    return tmp_path


def _touch(path, text):
    path.write_text(text)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))  # a later time even on a coarse clock


def test_caches_a_build_writes_itself_are_no_change(tmp_path):
    root = _ws(tmp_path)
    rev = Revisions(root)
    before = rev.fingerprint()
    run = root / ".orch" / "run"
    # every build wrote these (a "last seen" time, the ticket index, add-on needs): each write started the next build
    _touch(run / "last-seen.json", json.dumps({"focus": "2026-11-19T01:00:00Z"}))
    _touch(run / "ticket-index.json", "{}")
    _touch(run / "pull-checks.json", "{}")
    _touch(run / "usage-cache.json", "{}")
    _touch(run / "needs-cache" / "focus.json", "[]")
    assert rev.fingerprint() == before


def test_the_sandbox_turned_on_or_off_counts(tmp_path, monkeypatch):
    """ORCH-6781: a ticket names what it is allowed only while the sandbox is on, so the stored copy is built anew."""
    from orch import addons

    home = tmp_path / "orch-home"
    home.mkdir()
    monkeypatch.setattr(addons, "home", lambda: home)
    rev = Revisions(_ws(tmp_path))
    before = rev.fingerprint()
    _touch(home / "sandbox.json", '{"ws": {"mode": "off"}}')
    assert rev.fingerprint() != before


def test_tickets_runs_and_chat_still_count(tmp_path):
    root = _ws(tmp_path)
    rev = Revisions(root)
    seen = {rev.fingerprint()}
    for path, text in (
        (root / ".orch" / "tickets" / "t_aaaaaa.json", '{"id": "t_aaaaaa", "title": "changed"}'),
        (root / ".orch" / "tickets" / "t_bbbbbb.json", '{"id": "t_bbbbbb"}'),
        (root / ".orch" / "run" / "tickets" / "t_aaaaaa.json", "{}"),
        (root / ".orch" / "chat" / "2026-11-19.json", "[]"),
        (root / ".orch" / "chat" / "dm" / "ws_abcdefghij.json", "{}"),
        (root / ".orch" / "inbox" / "m1.json", "{}"),
    ):
        _touch(path, text)
        sig = rev.fingerprint()
        assert sig not in seen, path
        seen.add(sig)


def test_ticket_artifacts_are_no_change(tmp_path):
    root = _ws(tmp_path)
    rev = Revisions(root)
    before = rev.fingerprint()
    art = root / ".orch" / "tickets" / "t_aaaaaa" / "artifacts"
    art.mkdir(parents=True)
    (art / "report.json").write_text("{}")
    assert rev.fingerprint() == before


def test_a_page_request_uses_the_watchers_last_look(tmp_path):
    root = _ws(tmp_path)
    looks = []

    class Counted(Revisions):
        def fingerprint(self, ticket_files=None):
            looks.append(1)
            return super().fingerprint(ticket_files)

    rev = Counted(root)
    assert rev.current() == rev.fingerprint()  # no watcher: a new look each time
    assert len(looks) == 2
    assert rev.join()
    try:
        with rev.condition:
            rev.condition.wait_for(lambda: rev.seen, timeout=5)
        n = len(looks)
        for _ in range(20):
            assert rev.current() == rev.seen
        assert len(looks) - n <= 2  # only the watcher's own looks, not one per request
    finally:
        rev.leave()
        rev.close()


def test_big_run_folders_that_hold_no_state_are_not_walked(tmp_path, monkeypatch):
    """ORCH-2687: output logs, waiting messages and the own-lines record were 13,000 of 13,500 run files in one
    workspace. A change there is no news for the page, and a look does not even list them."""
    from orch_dashboard import events

    root = _ws(tmp_path)
    run = root / ".orch" / "run"
    for d in ("logs", "pending", "own-lines"):
        (run / d).mkdir()
    rev = Revisions(root)
    before = rev.fingerprint()
    _touch(run / "logs" / "t_aaaaaa-script-20261204T162515Z.log", "out")
    _touch(run / "logs" / "report.json", "{}")
    _touch(run / "pending" / "t_aaaaaa.jsonl", "{}\n")
    _touch(run / "own-lines" / "t_aaaaaa.json", "{}")
    assert rev.fingerprint() == before
    walked = []
    real = os.walk

    def walk(top, *a, **kw):
        for parent, dirs, files in real(top, *a, **kw):
            walked.append(os.path.basename(parent))
            yield parent, dirs, files

    monkeypatch.setattr(events.os, "walk", walk)
    rev.fingerprint()
    assert "tickets" in walked and not {"logs", "pending", "own-lines"} & set(walked)
    # a folder of that name deeper down is state like any other record
    (run / "relay" / "pending").mkdir(parents=True)
    _touch(run / "relay" / "pending" / "m1.json", "{}")
    assert rev.fingerprint() != before


def test_an_add_on_made_here_changes_the_revision(tmp_path):
    """ORCH-4321: a helper makes or changes an add-on in .orch/own-addons while the page is open: the Made here row
    and its banner come at the next look, not with the 120 s safety rebuild."""
    root = _ws(tmp_path)
    rev = Revisions(root)
    before = rev.fingerprint()
    folder = root / ".orch" / "own-addons" / "printer"
    folder.mkdir(parents=True)
    (folder / "main.py").write_text("print(1)\n")
    made = rev.fingerprint()
    assert made != before
    _touch(folder / "main.py", "print(2)\n")
    assert rev.fingerprint() != made


def test_an_ask_list_saved_by_hand_changes_the_revision(tmp_path):
    """ORCH-5451: Settings showed the old list (or orch's default) for up to 120 s after a save in an editor."""
    root = _ws(tmp_path)
    rev = Revisions(root)
    before = rev.fingerprint()
    (root / ".orch" / "ask-when.md").write_bytes("- Prüfe zuerst\n".encode("cp1252"))
    written = rev.fingerprint()
    assert written != before
    (root / ".orch" / "ask-when.md").unlink()
    assert rev.fingerprint() == before


def test_a_quiet_watcher_looks_at_every_file_only_now_and_then(tmp_path, monkeypatch):
    """ORCH-5790: at 10,000 tickets the watcher took the time and size of every file again and again while nothing
    happened. A folder whose own time did not move got no new, replaced or removed file."""
    from orch_dashboard import events

    root = _ws(tmp_path)
    monkeypatch.setattr(events, "FULL_FACTOR", 10_000_000)  # never due by time in this test
    rev, looks = Revisions(root), []
    real = rev.fingerprint
    monkeypatch.setattr(rev, "fingerprint", lambda files=None: looks.append(1) or real(files))
    assert rev.join()
    try:
        end = time.monotonic() + 10
        while len(looks) < events.QUIET_LOOKS + 1 and time.monotonic() < end:
            time.sleep(0.05)
        time.sleep(1.0)
        n = len(looks)
        time.sleep(1.5)
        assert len(looks) == n  # nothing happened: only the folders are looked at
        before = rev.seen
        new = root / ".orch" / "tickets" / ".t_cccccc.tmp"
        new.write_text("{}")
        os.replace(new, root / ".orch" / "tickets" / "t_aaaaaa.json")  # as orch writes a ticket
        end = time.monotonic() + 5
        while rev.seen == before and time.monotonic() < end:
            time.sleep(0.05)
        assert rev.seen != before
    finally:
        rev.leave()
        rev.close()


def test_a_file_changed_in_place_is_still_seen(tmp_path):
    """A hand edit that writes into the file moves no folder's time: the full look, now and then, finds it."""
    root = _ws(tmp_path)
    rev = Revisions(root)
    assert rev.join()
    try:
        time.sleep(1.5)
        before = rev.seen
        _touch(root / ".orch" / "tickets" / "t_aaaaaa.json", '{"id": "t_aaaaaa", "title": "by hand"}')
        # what the watcher promises, not how fast this computer is: the next full look comes after 100 times one
        # look, FULL_MOST at the latest (a look of 0.05 s on a busy computer already passed the 5 s waited here)
        end = time.monotonic() + FULL_MOST + 15
        while rev.seen == before and time.monotonic() < end:
            time.sleep(0.05)
        assert rev.seen != before
    finally:
        rev.leave()
        rev.close()


def test_the_minute_notes_of_the_background_passes_are_no_change(tmp_path):
    """ORCH-5790: the helper watcher and the background service write when they last looked, once a minute. Each write
    started a build of the whole state, 5 to 8 processor seconds at 10,000 tickets, twice a minute with nothing going
    on. What the page shows of these files still counts: which ticket was continued already."""
    root = _ws(tmp_path)
    rev = Revisions(root)
    run = root / ".orch" / "run"
    _touch(run / "tend.json", json.dumps({"t_aaaaaa": {"at": 1}}))
    _touch(run / "own-passes.json", json.dumps({"asked": {"at": 1, "from": "automation"}}))
    before = rev.fingerprint()
    _touch(run / "tend.json", json.dumps({"t_aaaaaa": {"at": 2}, "looked": {"at": 2}}))
    _touch(run / "own-passes.json", json.dumps({"asked": {"at": 2, "from": "automation"}}))
    assert rev.fingerprint() == before
    _touch(run / "tend.json", json.dumps({"gone:t_aaaaaa": {"done": 1}}))
    assert rev.fingerprint() != before
    _touch(run / "tend.json", "{broken")
    assert rev.fingerprint() == before


def test_the_background_service_that_starts_or_stops_looking_is_a_change(tmp_path, monkeypatch):
    """Settings says whether a switch that is on does anything here (core ownpasses.runs_here)."""
    from orch import ownpasses

    rev = Revisions(_ws(tmp_path))
    monkeypatch.setattr(ownpasses, "runs_here", lambda root: False)
    before = rev.fingerprint()
    monkeypatch.setattr(ownpasses, "runs_here", lambda root: True)
    assert rev.fingerprint() != before
