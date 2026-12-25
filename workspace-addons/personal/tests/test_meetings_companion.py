"""Meetings 7 (ORCH-1269): a call orch Companion recorded shows on Meetings with its transcript, once the transcript
is done; before that Meetings says it is being transcribed (or the plain problem). Companion asked everyone before it
recorded, so Meetings does not ask again. With two workspaces (personal and work) on one Mac, Companion asks after
the call which gets it; only the workspaces the person picked see it (owner, 22 Nov)."""

import contextlib
import hashlib
import json
import os
import subprocess
import sys
import time
import unicodedata
import uuid
from pathlib import Path

import pytest
from conftest import as_helper, jrun
from test_meetings_live import companion_home, on, write_now  # noqa: F401  (fixture)

from orch_personal import api, meetings
from orch_personal.store import Refused

ISO = "%Y-%m-%dT%H:%M:%SZ"


def iso(ago=0.0):
    return time.strftime(ISO, time.gmtime(time.time() - ago))


def wid(root):
    """The name a workspace's companion way in has in Companion's folder (companion_files.me)."""
    way = Path(root) / ".orch" / "addons" / "personal" / "ways" / "companion"
    return hashlib.sha256(str(way.resolve()).encode()).hexdigest()[:16]


def recording(
    home,
    minutes=12,
    state="done",
    transcript=None,
    consent="agreed",
    rid=None,
    made_for=None,
    pick=None,
    started_ago=None,
):
    rid = rid or str(uuid.uuid4())
    d = home / "recordings" / rid
    d.mkdir(parents=True)
    info = {
        "v": 1,
        "id": rid,
        "app": "Teams",
        "started": iso(minutes * 60 + 60 if started_ago is None else started_ago),
        "state": state,
        "consent": {"answer": consent, "at": iso(minutes * 60 + 70)},
        "for": made_for if made_for is not None else [wid(os.environ["ORCH_ROOT"])],
    }
    if state != "recording":
        info["ended"] = iso(60)
    (d / "info.json").write_text(json.dumps(info))
    if transcript is not None:
        (d / "transcript.json").write_text(json.dumps({"v": 1, "id": rid, **transcript}))
    if pick is not None:
        (d / "pick.json").write_text(json.dumps({"v": 1, "for": pick, "at": iso(30)}))
    return rid


LINES = [
    {"start": 1.2, "end": 3.0, "who": "me", "text": "Grüezi zäme, chönd mer afange?"},
    {"start": 4.0, "end": 9.5, "who": "others", "text": "Ja, gern. Zuerst die Offerte für Helvetia."},
    {"start": 3725.0, "end": 3730.0, "who": "others", "text": "Dann bis nächste Woche."},
]


def test_a_transcribed_call_arrives_with_its_transcript_without_a_second_ask(cli, ws, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    rid = recording(companion_home, transcript={"state": "done", "minutes": 62, "lines": LINES})
    on(cli, ws)
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["problems"] == [] and r["new"] == 0 and r["taken"] == 1
    d = jrun(cli, "meetings", "list")[1]
    assert d["waiting"] == [] and d["pending"] == []
    (m,) = d["meetings"]
    assert m["title"] == "Teams call" and m["minutes"] == 62
    full = jrun(cli, "meetings", "show", m["id"])[1]
    assert [(x["who"], x["at"], x["text"]) for x in full["transcript"]] == [
        ("Me", "00:01", "Grüezi zäme, chönd mer afange?"),
        ("Others", "00:04", "Ja, gern. Zuerst die Offerte für Helvetia."),
        ("Others", "1:02:05", "Dann bis nächste Woche."),
    ]
    saved = meetings.load(ws, m["id"])
    assert saved["ref"] == rid and saved["consent"]["by"] == "recorder:orch Companion"
    assert saved["consent"]["words"] == meetings.CONSENT_WORDS
    tile = api._meetings_tile(ws, {}, [], api.Who(helper=False, by="human"))
    assert tile["status"] == "1 meeting" and tile["line"] == "Teams call"


def test_a_recording_that_broke_off_says_where_in_meetings_and_on_the_ticket(cli, ws, companion_home):  # noqa: F811
    """ORCH-5498: Companion writes cut_at into transcript.json (ORCH-3800); Meetings dropped it, so a part of a
    meeting read as the whole one. A whole recording looks as before."""
    write_now(companion_home, "idle")
    cut_off = {"state": "done", "minutes": 62, "lines": LINES[:2], "cut_at": 602.4}
    recording(companion_home, transcript=cut_off)
    recording(companion_home, minutes=20, transcript={"state": "done", "minutes": 20, "lines": LINES[:2]})
    on(cli, ws)
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 2
    rows = {m["minutes"]: m["id"] for m in jrun(cli, "meetings", "list")[1]["meetings"]}
    words = (
        "The recording breaks off at 10:02. "
        "What comes after it could not be read, so it is not in this transcript."
    )
    cut = meetings.load(ws, rows[62])
    assert cut["cut_at"] == "10:02" and meetings.cut_words(cut) == words
    assert jrun(cli, "meetings", "show", rows[62])[1]["cut_words"] == words  # what the Meetings page shows
    code, out, _ = cli("meetings", "show", rows[62])
    assert code == 0 and words in out
    for with_transcript in (True, False):  # the whole meeting on a ticket, and summary and steps only
        assert f"\n_{words}_\n" in meetings.as_markdown(cut, with_transcript, "note")
    whole = meetings.load(ws, rows[20])
    assert "cut_at" not in whole and meetings.cut_words(whole) == ""
    assert jrun(cli, "meetings", "show", rows[20])[1]["cut_words"] == ""
    assert "breaks off" not in meetings.as_markdown(whole, True, "note")
    code, out, _ = cli("meetings", "show", rows[20])
    assert code == 0 and "Transcript (2 lines)" in out and "breaks off" not in out


def test_only_a_real_break_off_time_changes_what_the_way_in_gives(tmp_path, monkeypatch):
    """The rev of a whole recording stays what it was; a cut_at alone changes it, so a read that spans the
    change starts over. A cut_at that is no time (true, text, negative, not finite) counts as none."""
    import importlib.util
    import io
    import sys

    template = Path(meetings.__file__).parent / "way_templates" / "companion"
    monkeypatch.syspath_prepend(str(template))
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"action": "none"}'))
    monkeypatch.setenv("HOME", str(tmp_path))  # the way in lists the recordings when it is loaded: none here
    spec = importlib.util.spec_from_file_location("companion_meetings_way", template / "meetings.py")
    way = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(way)
    whole = {"lines": LINES}
    old_rev = hashlib.sha256(json.dumps(LINES, sort_keys=True).encode()).hexdigest()[:16]
    assert way._rev(whole) == old_rev
    assert way._rev({**whole, "cut_at": 602.4}) not in (old_rev, way._rev({**whole, "cut_at": 30}))
    for bad in (True, "602", -1, float("nan"), float("inf"), None):
        assert way._cut({"cut_at": bad}) is None and way._rev({**whole, "cut_at": bad}) == old_rev
    assert way._cut({"cut_at": 0}) == 0.0


def test_waiting_and_failed_calls_say_so_and_arrive_later(cli, ws, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    soon = recording(companion_home, transcript=None)
    down = (
        "Transcript waits: the transcription service cannot be reached. orch Companion tries again at 14:05."
    )
    late = recording(companion_home, transcript={"state": "waiting", "problem": down})
    gone = recording(companion_home, transcript={"state": "failed", "problem": ""})
    on(cli, ws)
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["new"] == 0 and r["taken"] == 0
    d = jrun(cli, "meetings", "list")[1]
    assert d["meetings"] == []
    words = sorted(p["words"] for p in d["pending"])
    assert words == sorted(
        [
            "Being transcribed. It arrives here when the transcript is ready.",
            down,
            "The transcript could not be made. The recording is kept.",
        ]
    )
    assert all(p["source"] == "orch Companion" and p["title"] == "Teams call" for p in d["pending"])
    assert len({soon, late, gone}) == 3  # a call still being recorded: see the ORCH-3047 tests below
    # the service is back: the transcript is done and the call arrives; it is no longer pending
    (companion_home / "recordings" / late / "transcript.json").write_text(
        json.dumps({"v": 1, "id": late, "state": "done", "lines": LINES[:1]})
    )
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["taken"] == 1
    d = jrun(cli, "meetings", "list")[1]
    assert len(d["meetings"]) == 1 and len(d["pending"]) == 2


# The way in runs in a clean environment without libfaketime (clock.yml): it reads the real time while write_now
# stamps the moved one, so no now.json looks fresh there (same reason as test_meetings_live).
real_clock = pytest.mark.skipif(
    "faketime" in os.environ.get("LD_PRELOAD", ""), reason="the way in sees the real clock, not libfaketime's"
)
CUT = "Cut off. What was recorded is kept and is transcribed once orch Companion is open."


def pending_words(cli):
    assert jrun(cli, "meetings", "pickup")[0] == 0
    return [p["words"] for p in jrun(cli, "meetings", "list")[1]["pending"]]


@real_clock
def test_a_call_cut_off_while_recording_says_so_and_arrives_once_companion_is_back(cli, ws, companion_home):  # noqa: F811
    """ORCH-3047: orch Companion quit, crashed or the lid was shut mid-call: the recording keeps "recording" and
    no end. It is never "Being recorded." again; what was recorded is transcribed when Companion runs."""
    rid = recording(companion_home, state="recording")
    write_now(companion_home, "call", recording_id=rid)
    on(cli, ws)
    assert pending_words(cli) == ["Being recorded."]
    # Companion is gone: its last now.json still names the recording but is hours old
    write_now(companion_home, "call", ago=3 * 3600, recording_id=rid)
    assert pending_words(cli) == [CUT]
    tile = api._meetings_tile(ws, {}, [], api.Who(helper=False, by="human"))
    assert tile["line"] == f"Teams call: {CUT}"
    (companion_home / "now.json").unlink()  # or it left no now.json at all
    assert pending_words(cli) == [CUT]
    # Companion runs again and makes no recording: still cut off until it closed this one
    write_now(companion_home, "idle")
    assert pending_words(cli) == [CUT]
    # it closes the recording (stopped, with an end) and transcribes what was recorded
    info = companion_home / "recordings" / rid / "info.json"
    info.write_text(json.dumps({**json.loads(info.read_text()), "state": "stopped", "ended": iso(3 * 3600)}))
    assert pending_words(cli) == ["Being transcribed. It arrives here when the transcript is ready."]
    (companion_home / "recordings" / rid / "transcript.json").write_text(
        json.dumps({"v": 1, "id": rid, "state": "done", "minutes": 7, "lines": LINES})
    )
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 1
    d = jrun(cli, "meetings", "list")[1]
    assert d["pending"] == [] and [m["minutes"] for m in d["meetings"]] == [7]


@real_clock
def test_being_recorded_only_while_companion_names_the_recording_in_a_fresh_now(cli, ws, companion_home):  # noqa: F811
    """The time limit: Companion writes now.json at least every 15 s; one older than 45 s no longer counts."""
    rid = recording(companion_home, state="recording")
    on(cli, ws)
    write_now(companion_home, "call", ago=30, recording_id=rid)  # a late heartbeat, still inside the limit
    assert pending_words(cli) == ["Being recorded."]
    write_now(companion_home, "idle", recording_id=rid)  # paused, or recorded with no call ("Record now")
    assert pending_words(cli) == ["Being recorded."]
    write_now(companion_home, "call", ago=60, recording_id=rid)  # past the limit
    assert pending_words(cli) == [CUT]
    write_now(companion_home, "call", recording_id=str(uuid.uuid4()))  # Companion records another call now
    assert pending_words(cli) == [CUT]
    write_now(companion_home, "call", recording_id=["odd"])
    assert pending_words(cli) == [CUT]


@real_clock
def test_a_recording_started_a_moment_ago_is_being_recorded_before_now_json_names_it(cli, ws, companion_home):  # noqa: F811
    recording(companion_home, state="recording", started_ago=5)
    write_now(companion_home, "call")  # written before the recording started
    on(cli, ws)
    assert pending_words(cli) == ["Being recorded."]


def test_a_cut_off_recording_whose_transcript_is_done_arrives_as_a_meeting(cli, ws, companion_home):  # noqa: F811
    """Companion transcribed what was recorded before it closed the recording: the call arrives all the same."""
    write_now(companion_home, "idle")
    rid = recording(companion_home, state="recording", transcript={"state": "done", "lines": LINES})
    bad = recording(companion_home, state="recording", transcript={"state": "failed", "problem": ""})
    on(cli, ws)
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 1
    d = jrun(cli, "meetings", "list")[1]
    assert [meetings.load(ws, m["id"])["ref"] for m in d["meetings"]] == [rid]
    assert [p["words"] for p in d["pending"]] == ["The transcript could not be made. The recording is kept."]
    assert bad != rid


def test_odd_files_are_never_shown(cli, ws, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    recording(companion_home, consent="declined", transcript={"state": "done", "lines": LINES})
    rid = recording(companion_home, transcript={"state": "done", "lines": LINES})
    (companion_home / "recordings" / rid / "transcript.json").write_text("{broken")
    other = recording(companion_home, transcript={"state": "done", "lines": LINES})
    t = companion_home / "recordings" / other / "transcript.json"
    t.write_text(json.dumps({"v": 1, "id": "someone-else", "state": "done", "lines": LINES}))
    (companion_home / "recordings" / "not-an-id").mkdir()
    linked = companion_home / "recordings" / str(uuid.uuid4())
    linked.symlink_to(companion_home / "recordings" / rid)
    on(cli, ws)
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["taken"] == 0 and r["problems"] == []
    d = jrun(cli, "meetings", "list")[1]
    assert d["meetings"] == []
    assert len(d["pending"]) == 2  # broken and wrong id: still waiting for a transcript, never read


def test_a_long_transcript_comes_in_pages(cli, ws, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    many = [
        {"start": i * 2.0, "end": i * 2.0 + 1, "who": "me" if i % 2 else "others", "text": f"Satz {i}"}
        for i in range(1201)
    ]
    recording(companion_home, transcript={"state": "done", "lines": many})
    on(cli, ws)
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 1
    mid = jrun(cli, "meetings", "list")[1]["meetings"][0]["id"]
    got = jrun(cli, "meetings", "show", mid)[1]["transcript"]
    assert len(got) == 1201 and got[-1]["text"] == "Satz 1200" and got[-1]["at"] == "40:00"


def _work(tmp_path, monkeypatch):
    work = tmp_path / "work"
    (work / ".orch" / "tickets").mkdir(parents=True)
    return work


def _use(monkeypatch, root):
    monkeypatch.setenv("ORCH_ROOT", str(root))


def test_only_the_picked_workspace_gets_the_call(cli, ws, tmp_path, monkeypatch, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    work = _work(tmp_path, monkeypatch)
    both = [wid(ws), wid(work)]
    rid = recording(companion_home, transcript={"state": "done", "lines": LINES}, made_for=both)
    on(cli, ws)
    _use(monkeypatch, work)
    on(cli, work)
    for root in (ws, work):  # not picked yet: neither workspace sees anything of it, not even the time
        _use(monkeypatch, root)
        assert jrun(cli, "meetings", "pickup")[1]["taken"] == 0
        d = jrun(cli, "meetings", "list")[1]
        assert d["meetings"] == [] and d["pending"] == []
    pick = companion_home / "recordings" / rid / "pick.json"
    pick.write_text(json.dumps({"v": 1, "for": [wid(work)], "at": iso(1)}))
    _use(monkeypatch, work)
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 1
    d = jrun(cli, "meetings", "list")[1]
    assert len(d["meetings"]) == 1 and d["pending"] == []
    assert len(jrun(cli, "meetings", "show", d["meetings"][0]["id"])[1]["transcript"]) == 3
    _use(monkeypatch, ws)  # the personal workspace never gets it
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 0
    d = jrun(cli, "meetings", "list")[1]
    assert d["meetings"] == [] and d["pending"] == []


def test_both_get_the_call_when_both_are_picked(cli, ws, tmp_path, monkeypatch, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    work = _work(tmp_path, monkeypatch)
    both = [wid(ws), wid(work)]
    recording(companion_home, transcript={"state": "done", "lines": LINES}, made_for=both, pick=both)
    on(cli, ws)
    _use(monkeypatch, work)
    on(cli, work)
    for root in (ws, work):
        _use(monkeypatch, root)
        assert jrun(cli, "meetings", "pickup")[1]["taken"] == 1
    mid = jrun(cli, "meetings", "list")[1]["meetings"][0]["id"]
    assert jrun(cli, "meetings", "delete", mid)[0] == 0  # deleting it in work keeps it in personal
    _use(monkeypatch, ws)
    assert len(jrun(cli, "meetings", "list")[1]["meetings"]) == 1


def test_a_call_made_for_another_workspace_is_never_shown(cli, ws, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    recording(companion_home, transcript={"state": "done", "lines": LINES}, made_for=["0123456789abcdef"])
    recording(companion_home, transcript={"state": "done", "lines": LINES}, made_for=[])
    on(cli, ws)
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 0
    d = jrun(cli, "meetings", "list")[1]
    assert d["meetings"] == [] and d["pending"] == []


def test_the_workspace_hands_its_name_to_companion(cli, ws, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    on(cli, ws)
    from orch_personal import meetings_live, ways

    meetings_live.look(ws)
    wanted = companion_home / "wanted" / f"{wid(ws)}.json"
    assert json.loads(wanted.read_text())["name"] == "ws"
    ways.check(ws, "companion")  # the self-check renews the file without a name: the name stays
    assert json.loads(wanted.read_text())["name"] == "ws"


def test_a_helper_sees_no_pending_calls(cli, ws, monkeypatch, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    recording(companion_home, transcript={"state": "waiting"})
    on(cli, ws)
    jrun(cli, "meetings", "pickup")
    assert len(jrun(cli, "meetings", "list")[1]["pending"]) == 1
    jrun(cli, "meetings", "rules", "--read", "all")
    as_helper(monkeypatch)
    code, d = jrun(cli, "meetings", "list")
    assert code != 0 or d["pending"] == []


def test_one_odd_recording_never_hides_the_others(cli, ws, companion_home):  # noqa: F811
    write_now(companion_home, "idle")
    odd = recording(companion_home, transcript={"state": "done", "lines": LINES})
    info = companion_home / "recordings" / odd / "info.json"
    data = json.loads(info.read_text())
    data.update(started="2026-11-22T10:00:00", ended="2026-11-22T10:30:00+01:00")  # one without a zone
    info.write_text(json.dumps(data))
    recording(companion_home, transcript={"state": "done", "minutes": 1e308, "lines": LINES})
    on(cli, ws)
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["problems"] == [] and r["taken"] == 2


def test_a_linked_recording_folder_is_never_read_by_name(cli, ws, companion_home):  # noqa: F811
    import subprocess
    import sys

    write_now(companion_home, "idle")
    real = recording(companion_home, transcript={"state": "done", "lines": LINES})
    alias = str(uuid.uuid4())
    (companion_home / "recordings" / alias).symlink_to(companion_home / "recordings" / real)
    on(cli, ws)
    way = ws / ".orch" / "addons" / "personal" / "ways" / "companion"
    for ref, ok in ((real, True), (alias, False)):
        p = subprocess.run(
            [sys.executable, "-B", "meetings.py"],
            cwd=way,
            check=False,
            input=json.dumps({"action": "meeting", "values": {"ref": ref}}),
            capture_output=True,
            text=True,
        )
        assert (p.returncode == 0) is ok, (ref, p.stderr)


# --- ORCH-1722: set up orch Companion and the transcription service with clicks -----------------------------------
SVC_KEY = "ort_" + "A1b2C3d4E5" * 4 + "xyz"


# The way in runs in a clean environment without libfaketime (clock.yml): it reads the real time while write_now
# stamps the moved one, so Companion never looks seen there (same reason as test_meetings_live).
@pytest.mark.skipif(
    "faketime" in os.environ.get("LD_PRELOAD", ""), reason="the way in sees the real clock, not libfaketime's"
)
def test_the_page_sets_up_companion_in_one_click_and_says_where_it_is(cli, ws, monkeypatch, companion_home):  # noqa: F811
    from orch_personal import meetings_live

    monkeypatch.setattr(meetings_live, "on_mac", lambda: True)
    assert jrun(cli, "add", "meetings")[0] == 0
    setup = lambda: api.meetings_list(ws, api.Who(helper=False, by="person"))["setup"]
    write_now(companion_home, "idle")  # the Mac app is open
    assert setup() == {
        "companion": "missing",
        "companion_seen": False,
        "mac": True,
        "service": {"set": False, "url": None, "from": None, "off": False, "relay": False},
    }
    from orch_personal import server

    for _ in range(2):  # again does nothing new
        assert server._act(ws, "meet_companion", {}) == {"way": "companion", "on": True}
    assert setup()["companion"] == "on" and setup()["companion_seen"] is False
    from orch_personal import meetings_live

    st = meetings_live.look(ws)
    assert setup()["companion_seen"] is True, st
    assert jrun(cli, "ways", "off", "companion")[0] == 0
    assert setup()["companion"] == "off" and setup()["companion_seen"] is False
    assert server._act(ws, "meet_companion", {})["on"] is True and setup()["companion"] == "on"


def test_the_setup_says_when_the_workspace_is_not_on_a_mac(cli, ws, monkeypatch, companion_home):  # noqa: F811
    """ORCH-5635: orch Companion is a Mac app; on Windows and Linux the page must not offer to turn it on."""
    import sys

    from orch_personal import meetings_live

    assert meetings_live.on_mac() is (sys.platform == "darwin")
    assert jrun(cli, "add", "meetings")[0] == 0
    setup = lambda: api.meetings_list(ws, api.Who(helper=False, by="person"))["setup"]
    for platform, mac in (("win32", False), ("linux", False), ("darwin", True)):
        with monkeypatch.context() as m:
            m.setattr(meetings_live, "on_mac", lambda platform=platform: platform == "darwin")
            assert setup()["mac"] is mac, platform


@real_clock
def test_a_way_in_stopped_by_a_change_asks_to_be_turned_on_again(cli, ws, companion_home):  # noqa: F811
    """ORCH-5635: a way in whose file changed runs nothing; the page said "not open on this Mac" with only the
    download. The setup now names it, so the page offers Turn on again."""
    from orch_personal import meetings_live, server

    setup = lambda: api.meetings_list(ws, api.Who(helper=False, by="person"))["setup"]
    write_now(companion_home, "idle")
    on(cli, ws)
    meetings_live.look(ws)
    assert setup()["companion"] == "on" and setup()["companion_seen"] is True
    way = ws / ".orch" / "addons" / "personal" / "ways" / "companion"
    (way / "now.py").write_text((way / "now.py").read_text() + "\n# changed by hand\n")
    assert setup()["companion"] == "changed" and setup()["companion_seen"] is False
    assert server._act(ws, "meet_companion", {})["on"] is True
    assert setup()["companion"] == "on"


def swift_wanted_name(name: str) -> str:
    """wantedName in companion/mac/workspaces.swift: only what can be printed, single spaces, then the first 40
    characters. orch Companion finds a workspace by comparing this with the name in its wanted file."""
    kept = "".join(c for c in name if c == " " or not (c.isspace() or unicodedata.category(c) == "Cc"))
    return " ".join(w for w in kept.split(" ") if w)[:40]


@pytest.mark.parametrize(
    "name",
    [
        "Marketing und Verkauf der Region Zürich Nord",  # 44 characters, the 40th is a space
        "Kundenprojekte Zentralschweiz und Tessin 2027",  # 45 characters, cut inside a word
        "Kunden  projekte Zentralschweiz und Tessin 2027",  # two spaces before the cut
        "Müller  +  Söhne",
    ],
)
def test_the_name_handed_over_is_the_one_looked_for(cli, ws, monkeypatch, companion_home, name):  # noqa: F811
    """ORCH-5635: the name was cut to 40 before the way in joined its words, so a name whose 40th character is a
    space arrived with 39 and orch Companion (which joins first and keeps the space) never found the workspace."""
    from orch import config

    from orch_personal import meetings_live

    monkeypatch.setattr(config, "workspace_name", lambda root: name)
    write_now(companion_home, "idle")
    on(cli, ws)
    meetings_live.look(ws)
    handed = json.loads((companion_home / "wanted" / f"{wid(ws)}.json").read_text())["name"]
    assert handed == swift_wanted_name(name)
    if name.startswith("Marketing"):
        assert name[39] == " " and len(handed) == 40 and handed.endswith(" ")
        # the way in's self-check renews the file with no name: the one kept stays as it was
        way = ws / ".orch" / "addons" / "personal" / "ways" / "companion"
        subprocess.run(
            [sys.executable, str(way / "check.py")], cwd=way, check=False, capture_output=True, timeout=30
        )
        assert json.loads((companion_home / "wanted" / f"{wid(ws)}.json").read_text())["name"] == handed


def test_a_helper_never_sets_up_companion_or_sees_the_setup(cli, ws, monkeypatch, companion_home):  # noqa: F811
    assert jrun(cli, "add", "meetings")[0] == 0
    helper = api.Who(helper=True, by="helper", ticket="t_abc123")
    with pytest.raises(Refused):
        api.meetings_setup_companion(ws, helper)
    with pytest.raises(Refused):
        api.meetings_service(ws, helper, "https://t.example", SVC_KEY, False)
    with pytest.raises(Refused):
        api.meetings_service(ws, helper, None, None, True)
    assert not (ws / ".orch" / "addons" / "personal" / "ways" / "companion").exists()
    assert api.meetings_list(ws, helper)["setup"] is None


def test_the_service_is_set_and_turned_off_and_the_key_is_never_answered(cli, ws, monkeypatch):
    from orch_personal import meetings_live, server

    assert jrun(cli, "add", "meetings")[0] == 0
    ans = server._act(ws, "meet_service", {"url": "https://transcription.example/", "key": SVC_KEY})
    assert ans == {"set": True, "url": "https://transcription.example"}
    listed = api.meetings_list(ws, api.Who(helper=False, by="person"))
    assert listed["setup"]["service"] == {
        "set": True,
        "url": "https://transcription.example",
        "from": "own",
        "off": False,
        "relay": False,
    }
    assert SVC_KEY not in json.dumps(listed)
    assert meetings_live.service(ws)["token"] == SVC_KEY
    kept = [p for p in (ws / ".orch").rglob("*") if p.is_file() and SVC_KEY in p.read_text(errors="ignore")]
    assert kept == [ws / ".orch" / "secrets" / "transcription.json"]
    assert server._act(ws, "meet_service", {"off": True})["set"] is False
    assert SVC_KEY not in (ws / ".orch" / "secrets" / "transcription.json").read_text()  # only the off mark


def test_a_wrong_address_or_key_is_refused_in_plain_words_without_the_key(ws):
    from orch_personal import server

    for url, key in (
        ("http://transcription.example", SVC_KEY),
        ("not a web address", SVC_KEY),
        ("https://transcription.example", "ort_short"),
    ):
        with pytest.raises(Refused) as e:
            server._act(ws, "meet_service", {"url": url, "key": key})
        assert "ort_short" not in str(e.value) and SVC_KEY not in str(e.value)
    with pytest.raises(Refused):
        server._act(ws, "meet_service", {"url": "https://transcription.example"})  # no key
    assert not (ws / ".orch" / "secrets" / "transcription.json").exists()


def test_an_hour_of_real_talk_arrives_whole(cli, ws, companion_home):  # noqa: F811
    """A page is at most 64 KB of text (ways.MAX_OUT). 500 lines of real talk (a sentence each, with umlauts) are
    more than that, so a page is cut by its size, not only by its number of lines; one long line fits a page."""
    write_now(companion_home, "idle")
    said = (
        "Wir müssen die Offerte für Helvetia bis Freitag fertig haben, und Lea prüft vorher noch die Zahlen. "
    )
    many = [
        {"start": i * 6.0, "end": i * 6.0 + 5, "who": "me" if i % 2 else "others", "text": f"{i}: {said}"}
        for i in range(700)
    ]
    many.append({"start": 4300.0, "end": 4310.0, "who": "others", "text": "ä" * 4000})
    recording(companion_home, transcript={"state": "done", "lines": many})
    on(cli, ws)
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["problems"] == [] and r["taken"] == 1, r
    mid = jrun(cli, "meetings", "list")[1]["meetings"][0]["id"]
    got = jrun(cli, "meetings", "show", mid)[1]["transcript"]
    assert (
        len(got) == 701 and got[699]["text"].startswith("699: Wir müssen") and got[700]["text"] == "ä" * 4000
    )


def test_an_in_person_recording_is_named_as_companion_names_it(cli, ws, companion_home):  # noqa: F811
    """Record now (no call app): Companion calls it "In-person meeting" everywhere; Meetings said "In person call"."""
    write_now(companion_home, "idle")
    rid = recording(companion_home, transcript={"state": "done", "minutes": 20, "lines": LINES})
    info = companion_home / "recordings" / rid / "info.json"
    info.write_text(json.dumps({**json.loads(info.read_text()), "app": "In person"}))
    on(cli, ws)
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 1
    (m,) = jrun(cli, "meetings", "list")[1]["meetings"]
    assert m["title"] == "In-person meeting"


def test_the_self_check_keeps_the_transcription_service_in_the_wanted_file(cli, ws, companion_home):  # noqa: F811
    """The self-check renewed the wanted file without the service, so until the next look Companion sent this
    workspace's recordings to its own service, or to none."""
    from orch_personal import meetings_live, server, ways

    write_now(companion_home, "idle")
    on(cli, ws)
    server._act(ws, "meet_service", {"url": "https://transcription.example/", "key": SVC_KEY})
    meetings_live.look(ws)
    wanted = companion_home / "wanted" / f"{wid(ws)}.json"
    service = {"url": "https://transcription.example", "token": SVC_KEY}
    assert json.loads(wanted.read_text())["service"] == service
    ways.check(ws, "companion")
    assert json.loads(wanted.read_text())["service"] == service
    server._act(ws, "meet_service", {"off": True})  # turned off: out of the file at once, and it stays out
    assert "service" not in json.loads(wanted.read_text())
    ways.check(ws, "companion")
    assert "service" not in json.loads(wanted.read_text())
