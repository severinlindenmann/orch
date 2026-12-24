"""ORCH-4231: orch.feed, the workspace's activity as one stream (`orch activity`, contracts/feed.md)."""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from orch import cli, feed, hider, reads, tickets
from orch.errors import Refused
from orch.record import RecordWriter

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
RUN = "r_8k2m01"
NOW = datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC)
HIDER = hider.Hider({"deploy-key": "KEYVALUE-abc123XYZ-secret"})
# a sentence never holds an internal id, a task id, a link or orch command text (ORCH-140, ORCH-3739)
_RAW = re.compile(
    r"\b(?:t|ws|m|h|r|q|pr|ph|rp)_[A-Za-z0-9]{4,}\b|\bc\d{1,4}\b|https?://"
    r"|\borch (?:ticket|check|ask|answer|relay|run|ref|record) "
)


def at(minute, second=0):
    return (NOW - timedelta(minutes=minute, seconds=-second)).strftime("%Y-%m-%dT%H:%M:%SZ")


def step(tid, n, minute, name="Read", files=None, kind="tool", agent="main", **extra):
    value = json.loads((CONTRACTS / "examples/activity/valid-step-started.json").read_text())
    value.update(run=RUN, ticket=tid, id=f"toolu_{n:04d}", at=at(minute), agent=agent, **extra)
    value["parent"] = None if agent == "main" else "main"
    value["used"] = {"kind": kind, "name": name, "action": None, "source": "builtin", "version": None}
    value["text"] = f"{name} ls -la /secret/path"  # what a step's own text may hold: never shown
    if files is not None:
        value["files"] = files
    return value


@pytest.fixture
def ws(proj):
    t = tickets.create(proj, "Fix the login page", "human:Severin")
    return proj, t


def sentences(answer):
    return [e["text"] for e in answer["events"]]


def test_every_source_becomes_plain_events(ws, monkeypatch):
    root, t = ws
    tid = t["id"]
    cid = tickets.check_add(root, tid, "Run the login tests", "agent:claude")[1]["id"]
    tickets.set_status(root, tid, "active", "agent:claude")
    tickets.check_record(root, tid, cid, "uv run pytest -q", 1, None, "agent:claude")
    tickets.ask(
        root,
        tid,
        "Which sign-in page do we keep?",
        ["The new one", "The old one"],
        "The new one",
        "agent:claude",
    )
    w = RecordWriter(root, hider=HIDER)
    w.append(step(tid, 1, 30, "Read", files=["src/login.py"]))
    w.append(step(tid, 2, 29, "Edit", files=["src/login.py", "src/auth.py"]))
    w.append(step(tid, 3, 28, "Bash"))
    w.append(step(tid, 4, 27, "orch", kind="skill"))
    answer = feed.read(root, NOW - timedelta(hours=1), now=NOW + timedelta(days=0, minutes=0))
    # the ticket's own lines are written "now" (real time): read them with a window around real time too
    live = feed.read(root, datetime.now(UTC) - timedelta(minutes=5))
    kinds = {e["kind"] for e in live["events"]} | {e["kind"] for e in answer["events"]}
    assert {"ticket", "task", "state", "test", "question"} <= kinds
    texts = sentences(answer)
    assert "Claude read login.py" in texts
    assert "Claude edited login.py and 1 more" in texts
    assert "Claude edited auth.py" in texts  # one file event per file written
    assert "Claude ran a command" in texts
    assert "Claude used the orch skill" in texts
    files = [e for e in answer["events"] if e["kind"] == "file"]
    assert [f["data"]["name"] for f in files] == ["login.py", "auth.py"]
    live_texts = sentences(live)
    assert "Severin made the ticket" in live_texts
    assert "Claude moved it to Working" in live_texts
    assert "Claude ran a check for Run the login tests: failed" in live_texts
    assert "Claude asked: Which sign-in page do we keep?" in live_texts
    q = next(e for e in live["events"] if e["kind"] == "question")
    assert q["needs_you"] is True and q["data"]["costly"] is None and q["data"]["open"] is True
    for e in answer["events"] + live["events"]:
        assert set(e) == {"id", "at", "ticket", "who", "kind", "text", "data", "needs_you"}
        assert e["kind"] in feed.KINDS and e["who"]["kind"] in feed.WHO_KINDS
        assert not _RAW.search(e["text"]), e["text"]
        assert "secret/path" not in e["text"] and "ls -la" not in e["text"]
        assert (
            e["ticket"]["key"] == t["key"] and e["ticket"]["state"] == "waiting"
        )  # it waits on the question now


def test_events_are_in_time_order_and_since_cuts(ws):
    root, t = ws
    w = RecordWriter(root, hider=HIDER)
    for n, minute in enumerate((50, 40, 10, 5)):
        w.append(step(t["id"], n, minute))
    answer = feed.read(root, NOW - timedelta(minutes=45), now=NOW)
    ats = [e["at"] for e in answer["events"] if e["kind"] == "step"]
    assert ats == sorted(ats) and len(ats) == 3
    assert answer["schema"] == "orch.feed/1" and answer["more"] is False


def test_a_hook_line_and_its_log_line_are_one_step(ws):
    root, t = ws
    w = RecordWriter(root, hider=HIDER)
    w.append(step(t["id"], 7, 10))
    w.append(step(t["id"], 7, 10, via="log", outcome={"ok": True, "error": None, "ms": 3}))
    answer = feed.read(root, NOW - timedelta(minutes=30), now=NOW)
    assert len([e for e in answer["events"] if e["kind"] == "step"]) == 1


def test_a_helper_of_the_helper_is_named_so(ws):
    root, t = ws
    w = RecordWriter(root, hider=HIDER)
    w.append(step(t["id"], 1, 10, "Bash", agent="h_1"))
    texts = sentences(feed.read(root, NOW - timedelta(minutes=30), now=NOW))
    assert texts == ["Claude's helper ran a command"]


# ---- history lines -------------------------------------------------------------------------------


def _ticket(history, **extra):
    return {
        "id": "t_abc123",
        "key": "WEB-12",
        "title": "Fix the login page",
        "status": "review",
        "checklist": [{"id": "c1", "text": "Run the login tests"}],
        "questions": [],
        "history": history,
        **extra,
    }


@pytest.mark.parametrize(
    "by,text,kind,words",
    [
        ("human:Severin", "Created", "ticket", "Severin made the ticket"),
        (
            "agent:claude",
            "Created under t_q7pi62",
            "ticket",
            "Claude made it as a sub-ticket of another ticket",
        ),
        (
            "agent:claude",
            "Created under ORCH-261 The new Focus",
            "ticket",
            "Claude made it as a sub-ticket of ORCH-261",
        ),
        ("agent:reviewer", "Status review -> done", "state", "The Reviewer moved it to Done"),
        ("orch", "Patched status (status open -> ready)", "state", "orch moved it to To do"),
        (
            "agent:claude",
            "Recorded a check run for c1 (exit 0)",
            "test",
            "Claude ran a check for Run the login tests: passed",
        ),
        ("agent:claude", "Check c1 done", "task", "Claude finished a task: Run the login tests"),
        ("agent:claude", "Added check c9", "task", "Claude added a task: a task"),
        (
            "agent:claude",
            "Added file report-2026-12-16.md",
            "file",
            "Claude added the file report-2026-12-16.md",
        ),
        ("agent:automation", "Claude started", "helper", "Claude started"),
        (
            "agent:pull-requests",
            "pull-requests refresh: checks Running -> Passed",
            "pull_request",
            "The checks passed",
        ),
        (
            "agent:pull-requests",
            "pull-requests refresh: merge Blocked -> Merged",
            "pull_request",
            "The pull request was merged",
        ),
        (
            "agent:merge-queue",
            "Merged https://github.com/o/r/pull/2799 with the group https://github.com/o/r/pull/2834 on green"
            " checks.",
            "pull_request",
            "The merge queue merged pull request #2799",
        ),
        (
            "agent:merge-queue",
            "Checks of https://github.com/o/r/pull/2302 failed: fix them, push, then add it to the merge"
            " queue again.",
            "pull_request",
            "The checks of pull request #2302 failed",
        ),
        (
            "agent:merge-queue",
            "https://github.com/o/r/pull/2426 left the merge queue: the helper waits.",
            "pull_request",
            "Pull request #2426 left the merge queue",
        ),
        (
            "agent:copilot",
            "Added reference https://github.com/o/r/pull/4615",  # written before 24 Dec 2026
            "pull_request",
            "Copilot linked pull request #4615",
        ),
        (
            "agent:copilot",
            "Added link https://github.com/o/r/pull/4615",
            "pull_request",
            "Copilot linked pull request #4615",
        ),
    ],
)
def test_history_lines_in_plain_words(by, text, kind, words):
    t = _ticket([{"at": at(1), "by": by, "text": text}])
    e = feed._history_event(t, t["history"][0], 0, feed._Names(Path("/nonexistent")))
    assert e is not None and e["kind"] == kind and e["text"] == words
    assert not _RAW.search(e["text"])


@pytest.mark.parametrize(
    "text",
    [
        "Set ext.automation",
        "pull-requests refresh: merge Blocked -> Not known yet",
        "pull-requests refresh: pr - -> #4615",
        "Reference GitHub #2799: status blocked -> merged",
        "Sent via orch relay send Management as reply to m_ab12cd34.",
        "Added reference https://example.com/some/page",
        "Added link https://example.com/some/page",
        "anything someone logged by hand with t_abc123 in it",
    ],
)
def test_lines_without_words_are_left_out(text):
    t = _ticket([{"at": at(1), "by": "agent:claude", "text": text}])
    assert feed._history_event(t, t["history"][0], 0, feed._Names(Path("/nonexistent"))) is None


def test_who_is_helper_person_or_orch():
    names = feed._Names(Path("/nonexistent"))
    assert names.who("agent:claude") == {"kind": "helper", "name": "Claude"}
    assert names.who("agent:codex") == {"kind": "helper", "name": "Codex"}
    assert names.who("human:Severin") == {"kind": "person", "name": "Severin"}
    assert names.who("human:relay.rp_izbfifun6yfi7gj9") == {"kind": "person", "name": "Someone"}
    assert names.who("agent:release-keeper (first look: claude)") == {
        "kind": "orch",
        "name": "Release keeper",
    }
    assert names.who("agent:merge-queue")["kind"] == "orch"
    assert names.who("orch") == {"kind": "orch", "name": "orch"}
    t = {"ext": {"relay": {"from": "ws_jp0vr5xh06", "from_name": "Management"}}}
    assert names.who("agent:relay from ws_jp0vr5xh06", t) == {"kind": "orch", "name": "Management"}
    assert names.who("agent:relay from ws_zzzzzzzzzz", t) == {"kind": "orch", "name": "Another workspace"}


def test_answers_show_an_option_never_free_text():
    t = _ticket(
        [
            {"at": at(2), "by": "agent:claude", "text": "Asked q1, waiting"},
            {"at": at(1), "by": "human:Severin", "text": "Answered q1: Yes"},
            {"at": at(1), "by": "human:Severin", "text": "Answered q2: my home address is Main St 1"},
        ],
        questions=[
            {"id": "q1", "text": "Ship it?", "options": ["Yes", "No"], "answer": "Yes"},
            {
                "id": "q2",
                "text": "Where?",
                "options": ["Here", "There"],
                "answer": "my home address is Main St 1",
            },
        ],
    )
    names = feed._Names(Path("/nonexistent"))
    asked, ans1, ans2 = (feed._history_event(t, h, n, names) for n, h in enumerate(t["history"]))
    assert asked["text"] == "Claude asked: Ship it?" and asked["needs_you"] is False  # answered by now
    assert ans1["text"] == "Severin answered: Yes"
    assert ans2["text"] == "Severin answered in their own words" and "Main St" not in json.dumps(ans2)


# ---- costly answers: from the question's structure, never its words ------------------------------


def test_costly_comes_from_the_structure():
    plain = {"id": "q1", "text": "Merge the CI change?", "options": ["Merge", "Not now"]}
    assert feed.costly(plain) is None  # the words say merge; the question does nothing by itself
    merge = {**plain, "action": {"merge": {"url": "https://github.com/o/r/pull/1"}}}
    assert feed.costly(merge) == {"answers": ["Merge"], "why": "It merges a pull request."}
    release = {**plain, "action": {"merge": {"url": "u", "release": True}}}
    assert feed.costly(release)["why"] == "It merges a release into the main line."
    assert feed.costly({**plain, "action": {"add_workspace": "ws_x"}})["answers"] == ["Add"]
    assert feed.costly({**plain, "action": {"start_when": {"ticket": "t_x"}}}) is None
    unknown = feed.costly({**plain, "action": {"something_new": {}}})
    assert unknown["answers"] == "all"  # an action this reader does not know: look first (fail closed)


def test_costly_card_kinds(monkeypatch):
    from orch import cardkinds

    q = {"id": "q1", "text": "Go?", "options": ["Yes", "No"], "card": {"type": "x"}}
    for kind, expect in (
        ("put_live", "all"),
        ("run_it", "all"),
        ("pictures", None),
        ("brand_new_kind", "all"),
    ):
        monkeypatch.setattr(cardkinds, "kind_of", lambda card, question_kind=None, merge=False, k=kind: k)
        got = feed.costly(q)
        assert (got and got["answers"]) == expect if expect else got is None


# ---- phone and sign-in lines ---------------------------------------------------------------------


def test_phone_and_signin_lines_and_the_private_switch(ws, monkeypatch):
    root, t = ws
    from orch import relay_view, signin

    sent_at = datetime.now(UTC) - timedelta(minutes=3)
    monkeypatch.setattr(
        relay_view,
        "_sent",
        lambda r: [
            {
                "id": "m_aa",
                "to": "phones",
                "type": "question",
                "at": sent_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "preview": "Is this done?",
                "ticket": t["id"],
            },
            {
                "id": "m_bb",
                "to": "ws_other1",
                "type": "text",
                "at": sent_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "preview": "hi",
            },
        ],
    )
    monkeypatch.setattr(
        signin,
        "log",
        lambda r, limit=50: [
            {
                "at": int(sent_at.timestamp()),
                "what": "signed_in",
                "person": "p_lea001",
                "device": "Safari on iPhone",
            },
            {"at": int(sent_at.timestamp()), "what": "wrong_code", "person": "p_max002"},
        ],
    )
    monkeypatch.setattr(
        signin, "people", lambda r: [{"id": "p_lea001", "name": "Lea"}, {"id": "p_max002", "name": "Max"}]
    )
    since = datetime.now(UTC) - timedelta(minutes=10)
    everything = feed.read(root, since)
    texts = sentences(everything)
    assert "orch sent a question to the phone: Is this done?" in texts
    assert "Lea signed in on Safari on iPhone" in texts
    assert "A wrong sign-in code was typed for Max" in texts
    assert not any("hi" == x for x in texts)  # a message to another workspace is not a phone line
    hidden = feed.read(root, since, private=False)
    assert not {e["kind"] for e in hidden["events"]} & {"phone", "signin"}
    own = feed.read(root, since, private=False, person="p_lea001")
    assert [e["text"] for e in own["events"] if e["kind"] == "signin"] == [
        "Lea signed in on Safari on iPhone"
    ]


# ---- time, follow, the command -------------------------------------------------------------------


def test_parse_time():
    assert feed.parse_time("10m", NOW) == NOW - timedelta(minutes=10)
    assert feed.parse_time("2h", NOW) == NOW - timedelta(hours=2)
    assert feed.parse_time("3d", NOW) == NOW - timedelta(days=3)
    assert feed.parse_time(None, NOW) == NOW - timedelta(hours=1)
    assert feed.parse_time("2026-12-16T09:00:00Z", NOW) == datetime(2026, 12, 16, 9, tzinfo=UTC)
    with pytest.raises(feed.FeedError):
        feed.parse_time("yesterday-ish", NOW)


def test_more_than_seven_days_is_refused(ws):
    with pytest.raises(feed.FeedError):
        feed.read(ws[0], NOW - timedelta(days=8), now=NOW)


def test_follow_sends_each_new_event_once_and_late_lines_too(ws):
    root, t = ws
    w = RecordWriter(root, hider=HIDER)
    clock = {"now": NOW, "mono": 0.0}
    w.append(step(t["id"], 1, 5))
    rounds = []

    def sleep(_s):
        clock["mono"] += feed.POLL_SECONDS
        clock["now"] += timedelta(seconds=feed.POLL_SECONDS)
        rounds.append(1)
        if len(rounds) == 1:  # a line that lands late, with a time before the last round
            w.append(step(t["id"], 2, 1))
        if len(rounds) == 2:
            w.append(step(t["id"], 3, 0))

    got = []
    for item in feed.follow(
        root,
        NOW - timedelta(minutes=10),
        sleep=sleep,
        clock=lambda: clock["mono"],
        now=lambda: clock["now"],
        stop=lambda: len(rounds) >= 12,
    ):
        got.append(item)
    ids = [i["event"]["id"] for i in got if i["type"] == "event" and i["event"]["kind"] == "step"]
    assert len(ids) == 3 and len(set(ids)) == 3
    assert any(i["type"] == "ping" for i in got)  # nothing new for 15 s: a ping


def test_the_command_prints_json_and_plain_lines(ws, capsys):
    root, t = ws
    tickets.set_status(root, t["id"], "active", "agent:claude")
    assert cli.main(["activity", "--since", "10m", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["schema"] == "orch.feed/1"
    assert "Claude moved it to Working" in sentences(out)
    assert cli.main(["activity", "--since", "10m", "--ticket", t["key"]]) == 0
    text = capsys.readouterr().out
    assert "Claude moved it to Working" in text and t["key"] in text
    assert cli.main(["activity", "--since", "sometime"]) == 2
    assert "Give the time like" in capsys.readouterr().err


def test_the_dashboard_read_is_the_command_answer(ws):
    root, t = ws
    tickets.set_status(root, t["id"], "active", "agent:claude")
    here = reads.answer(root, ["activity", "--since", "10m", "--json"])
    assert "Claude moved it to Working" in sentences(here)
    with pytest.raises(reads.NotHere):
        reads.answer(root, ["activity", "--follow", "--json"])
    with pytest.raises(Refused):
        reads.answer(root, ["activity", "--since", "nonsense", "--json"])


# ---- found by the outside review ------------------------------------------------------------------------


def test_seven_days_asked_a_moment_ago_still_reads(ws):
    since = feed.parse_time("7d", NOW - timedelta(seconds=2))
    assert feed.read(ws[0], since, now=NOW)["since"] == "2026-12-09T10:00:00Z"


def test_every_time_has_one_form():
    t = _ticket([{"at": "2026-12-16T10:41:00.500+02:00", "by": "agent:claude", "text": "Created"}])
    e = feed._history_event(t, t["history"][0], 0, feed._Names(Path("/nonexistent")))
    assert e["at"] == "2026-12-16T08:41:00Z"


def test_a_parent_that_is_no_ticket_key_is_not_named():
    for raw in ("ws_jp0vr5xh06", "c3", "t_q7pi62"):
        t = _ticket([{"at": at(1), "by": "agent:claude", "text": f"Created under {raw}"}])
        e = feed._history_event(t, t["history"][0], 0, feed._Names(Path("/nonexistent")))
        assert e["text"] == "Claude made it as a sub-ticket of another ticket"


def test_two_wrong_codes_in_one_second_are_two_lines(ws, monkeypatch):
    from orch import signin

    when = int((datetime.now(UTC) - timedelta(minutes=1)).timestamp())
    same = {"at": when, "what": "wrong_code", "person": "p_max002"}
    monkeypatch.setattr(signin, "log", lambda r, limit=50: [dict(same), dict(same)])
    lines = [
        e
        for e in feed.read(ws[0], datetime.now(UTC) - timedelta(minutes=5))["events"]
        if e["kind"] == "signin"
    ]
    assert len(lines) == 2 and len({e["id"] for e in lines}) == 2


def test_a_file_outside_the_workspace_is_named_only_by_a_plain_name(ws):
    root, t = ws
    w = RecordWriter(root, hider=HIDER)
    for n, text in enumerate(("Write feed.py", "Write ls -la x.py", "Edit /etc/hosts", "Edit t_abc123.json")):
        line = step(t["id"], n, 10 - n, "Write" if text.startswith("Write") else "Edit", files=[])
        line["text"] = text
        w.append(line)
    texts = [
        e["text"]
        for e in feed.read(root, NOW - timedelta(minutes=30), now=NOW)["events"]
        if e["kind"] == "step"
    ]
    assert texts == [
        "Claude wrote feed.py",
        "Claude wrote a file",
        "Claude edited a file",
        "Claude edited a file",
    ]


def test_the_command_follows_with_one_json_item_per_line(ws, capsys, monkeypatch):
    ev = {"id": "x", "at": at(1), "ticket": None, "who": {"kind": "orch", "name": "orch"}, "kind": "phone"}
    ev |= {"text": "orch sent a notice to the phone", "data": {}, "needs_you": False}
    items = [{"type": "event", "event": ev}, {"type": "ping", "at": at(0)}]
    monkeypatch.setattr(feed, "follow", lambda root, since, ticket=None: iter(items))
    assert cli.main(["activity", "--follow", "--json"]) == 0
    assert [json.loads(x) for x in capsys.readouterr().out.splitlines()] == items
    assert cli.main(["activity", "--follow"]) == 0
    assert capsys.readouterr().out.strip().endswith("orch sent a notice to the phone")  # no ping line


@pytest.mark.parametrize("many", [1, 10_000])
def test_only_changed_runs_are_read_and_pending_is_listed_once(ws, monkeypatch, many):
    """ORCH-4755: 6,000 runs took 14 s (two file looks per run, one after another). The runs picked are the
    same with a few runs and with many (looked at side by side): a changed run file, or changed pending
    writes."""
    from orch import cli_record, record

    root, _ = ws
    base = record.record_dir(root)
    (base / "runs").mkdir(parents=True, exist_ok=True)
    (base / "pending" / "r_old00002").mkdir(parents=True)
    names = [f"r_old{n:05d}" for n in range(6)] + ["r_new00001"]
    for n in names:
        p = base / "runs" / f"{n}.jsonl"
        p.write_text("")
        if n.startswith("r_old"):
            os.utime(p, (1_700_000_000, 1_700_000_000))
    looks, picked = [], []
    real = os.lstat
    monkeypatch.setattr(cli_record, "_LOOK_MANY", many)
    monkeypatch.setattr(cli_record, "_known", lambda root: names)
    # os.lstat is the whole process's: a thread an earlier test left behind looks at files too (a path made
    # real is one look per part), so only the looks at this record count (ORCH-4837)
    own = os.fspath(base)

    def lstat(p, **k):
        if os.fspath(p).startswith(own):
            looks.append(str(p))
        return real(p, **k)

    monkeypatch.setattr(cli_record.os, "lstat", lstat)
    monkeypatch.setattr(cli_record, "_events", lambda root, runs, t, **k: (picked.extend(runs), ({}, []))[1])
    cli_record.events_since(root, datetime.now(UTC) - timedelta(hours=1))
    assert picked == ["r_old00002", "r_new00001"]
    assert len(looks) == len(names) + 1  # one per run, and one for the only run with pending writes


# ---- ORCH-5448: the lines orch writes itself, through the real writers -----------------------------------


def _live(root, kind):
    answer = feed.read(root, datetime.now(UTC) - timedelta(minutes=5))
    return [e for e in answer["events"] if e["kind"] == kind]


@pytest.mark.parametrize("draft", [False, True])
def test_a_helper_that_says_done_shows_the_move_to_review(ws, monkeypatch, draft):
    root, t = ws
    monkeypatch.setattr(tickets.ownerpick, "carries_draft", lambda ticket: draft)
    tickets.set_status(root, t["id"], "active", "agent:claude")
    tickets.set_summary(root, t["id"], "The login page is fixed.", "agent:claude")
    assert tickets.set_status(root, t["id"], "done", "agent:claude")["status"] == "review"
    e = _live(root, "state")[-1]
    assert e["text"] == "Claude moved it to Review"
    assert e["data"] == {"from": "active", "to": "review"}


def test_done_again_on_a_ticket_in_review_is_no_move(ws):
    root, t = ws
    tickets.set_status(root, t["id"], "active", "agent:claude")
    tickets.set_summary(root, t["id"], "The login page is fixed.", "agent:claude")
    tickets.set_status(root, t["id"], "done", "agent:claude")
    tickets.set_status(root, t["id"], "done", "agent:claude")
    assert [e["data"]["to"] for e in _live(root, "state")] == ["active", "review"]


def test_a_patch_to_done_shows_the_move_to_review_once(ws):
    root, t = ws
    tickets.set_status(root, t["id"], "active", "agent:claude")
    tickets.set_summary(root, t["id"], "The login page is fixed.", "agent:claude")
    revision = tickets.load(root, t["id"])["revision"]
    tickets.patch(root, t["id"], revision, '{"status": "done"}', "agent:claude")
    moves = [e["data"] for e in _live(root, "state")]
    assert len(moves) == 2 and moves[-1] == {"from": "active", "to": "review"}


@pytest.mark.parametrize("more", [{}, {"moved": "x"}, {"moved": {"from": ["t_abc123"]}}])
def test_a_review_line_without_a_known_from_still_shows(more):  # an older line, or a broken one from sync
    said = "agent:claude finished the work and sent it to Review"
    t = _ticket([{"at": at(1), "by": "agent:claude", "text": said, **more}])
    e = feed._history_event(t, t["history"][0], 0, feed._Names(Path("/nonexistent")))
    assert e["text"] == "Claude moved it to Review" and e["data"] == {"from": None, "to": "review"}


def test_a_question_asked_while_preparing_needs_you(ws, monkeypatch):
    from orch import prepare

    root, t = ws
    monkeypatch.setattr(prepare, "running_prepare", lambda *a, **k: True)
    tickets.ask(root, t["id"], "Which page?", ["New", "Old"], "New", "agent:claude")
    assert tickets.load(root, t["id"])["status"] == "open"  # Prepare's question leaves it in Backlog
    (e,) = _live(root, "question")
    assert e["text"] == "Claude asked: Which page?"
    assert e["needs_you"] is True and e["data"]["open"] is True


def test_an_attached_file_is_a_file_event(ws):
    root, t = ws
    tickets.attach(root, t["id"], "The plan.md", b"# Plan", "human:Severin")
    (e,) = _live(root, "file")
    assert e["text"] == "Severin added the file The plan.md"
    assert e["data"] == {"name": "The plan.md", "how": "added"}


def test_attached_in_a_line_logged_by_hand_is_no_file():
    t = _ticket([{"at": at(1), "by": "agent:claude", "text": "Attached the log to t_abc123 and went on"}])
    assert feed._history_event(t, t["history"][0], 0, feed._Names(Path("/nonexistent"))) is None
