"""Meetings (ORCH-650): a recorder way in hands over finished meetings; nothing is read before the person says that
everyone on the call agreed; next steps become tickets; helpers read only what the rules allow."""

import json
import stat
import sys
from pathlib import Path

import pytest
from conftest import as_helper, jrun, marked
from test_ways import make_way

PY = sys.executable

# A fake recorder: meetings come from meetings.json in its data folder; every call is logged there, so a test can
# see what was read. Two pages per meeting; rev "r2" on page 2 when the file says it changes while being read.
RECORDER = r"""
import json, os, sys, pathlib
req = json.load(sys.stdin)
data = pathlib.Path(os.environ["ORCH_PERSONAL_WAY_DATA"])
src = json.loads((data / "meetings.json").read_text())
with open(data / "calls.log", "a") as f:
    f.write(json.dumps(req) + "\n")
if req["action"] == "meetings":
    print(json.dumps({"meetings": [{k: v for k, v in m.items() if k in ("ref", "rev", "title", "started",
        "minutes", "people")} for m in src]}))
    sys.exit(0)
v = req["values"]
m = next(x for x in src if x["ref"] == v["ref"])
lines = m["transcript"]
if v.get("cursor") is None:
    print(json.dumps({"rev": m["rev"], "summary": m.get("summary", ""), "steps": m.get("steps", []),
                      "transcript": lines[:2], "next": "p2" if len(lines) > 2 else None}))
else:
    rev = m.get("rev_page2", m["rev"])
    print(json.dumps({"rev": rev, "transcript": lines[2:], "next": None}))
"""

HELVETIA = {
    "ref": "yg-2026-11-19-0900",
    "rev": "r1",
    "title": "Kundentermin Helvetia Logistik",
    "started": "2026-11-19T09:00:00Z",
    "minutes": 46,
    "people": ["Lea Brunner", "Marco Keller", "Petra Zingg"],
    "summary": "Helvetia wants route planning live before the Christmas peak 2027.",
    "steps": [
        {"text": "Offerte v2 mit Fixpreis Phase 1 senden", "who": "Lea Brunner", "due": "2026-11-20"},
        {"text": "Testzugang Lagersystem anfragen", "who": "Marco Keller", "due": "2026-11-19"},
    ],
    "transcript": [
        {
            "who": "Petra Zingg",
            "at": "09:02",
            "text": "Für uns ist entscheidend, dass die Tourenplanung läuft.",
        },
        {"who": "Severin", "at": "09:03", "text": "Phase 1 wäre die Planung für zwei Lager."},
        {"who": "Lea Brunner", "at": "09:10", "text": "Ich schicke bis Freitag eine Offerte v2."},
    ],
}


def recorder(ws, cli, meetings, turn_on=True):
    make_way(
        ws,
        slug="yogurt",
        name="Yogurt",
        part="meetings",
        actions={"meetings": [PY, "rec.py"], "meeting": [PY, "rec.py"]},
        files={"rec.py": RECORDER},
    )
    data = ws / ".orch" / "addons" / "personal" / "ways-data" / "yogurt"
    data.mkdir(parents=True, exist_ok=True)
    (data / "meetings.json").write_text(json.dumps(meetings), encoding="utf-8")
    if turn_on:
        assert jrun(cli, "ways", "on", "yogurt")[0] == 0
    return data


def calls(data):
    log = data / "calls.log"
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


@pytest.fixture
def fake_tickets(tmp_path, monkeypatch, ws):
    """A fake `orch` for `ticket new` (writes a ticket file, prints its id) and `ticket attach`."""
    log = tmp_path / "orch.log"
    script = tmp_path / "fake-orch"
    script.write_text(
        "#!" + sys.executable + "\n"
        "import json, sys, pathlib, os\n"
        "a = sys.argv[1:]\n"
        "data = sys.stdin.read()\n"
        f"log = pathlib.Path({str(log)!r})\n"
        "with open(log, 'a') as f: f.write(json.dumps({'argv': a, 'data': data}) + '\\n')\n"
        "if a[:2] == ['ticket', 'new']:\n"
        "    n = sum(1 for _ in open(log))\n"
        "    tid = f't_new{n:03d}'\n"
        f"    p = pathlib.Path({str(ws)!r}) / '.orch' / 'tickets' / (tid + '.json')\n"
        "    title = json.loads(data)['title'] if '--texts-stdin' in a else a[2]\n"
        "    p.write_text(json.dumps({'id': tid, 'key': f'DM1-{n}', 'title': title, 'status': 'open'}))\n"
        "    print(json.dumps({'id': tid, 'key': f'DM1-{n}'}))\n"
        "else:\n"
        "    print(json.dumps({'name': a[a.index('--name') + 1]}))\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("ORCH_BIN", str(script))
    return lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def taken_in(cli, ws, meetings=None):
    data = recorder(ws, cli, meetings or [HELVETIA])
    jrun(cli, "add", "meetings")
    jrun(cli, "meetings", "pickup")
    key = jrun(cli, "meetings", "list")[1]["waiting"][0]["key"]
    jrun(cli, "meetings", "agree", key, "yes")
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["taken"] == 1, r
    return data, jrun(cli, "meetings", "list")[1]["meetings"][0]["id"]


def test_meetings_is_a_part_and_needs_adding(cli, ws):
    code, d = jrun(cli, "meetings", "list")
    assert code == 2 and "orch personal add meetings" in d["error"]
    assert jrun(cli, "add", "meetings")[0] == 0
    d = jrun(cli, "today")[1]
    tile = next(t for t in d["parts"] if t["part"] == "meetings")
    assert tile["state"] == "empty" and "never the sound" in tile["uses"]
    assert all(s["part"] != "meetings" for s in d["soon"])


def test_nothing_is_read_before_the_person_says_everyone_agreed(cli, ws):
    data = recorder(ws, cli, [HELVETIA])
    jrun(cli, "add", "meetings")
    r = jrun(cli, "meetings", "pickup")[1]
    assert (r["new"], r["taken"]) == (1, 0)
    assert [c["action"] for c in calls(data)].count("meeting") == 0  # only the list, never the content
    d = jrun(cli, "meetings", "list")[1]
    assert d["meetings"] == [] and d["waiting"][0]["title"] == HELVETIA["title"]
    assert "Ask everyone" in d["consent"]
    needs = jrun(cli, "today")[1]["needs_you"]
    assert any("did everyone on the call agree" in n["title"] for n in needs)
    jrun(cli, "meetings", "pickup")  # a second look neither reads it nor lists it twice
    assert [c["action"] for c in calls(data)].count("meeting") == 0
    assert len(jrun(cli, "meetings", "list")[1]["waiting"]) == 1


def test_yes_takes_it_in_with_every_page(cli, ws):
    data, mid = taken_in(cli, ws)
    d = jrun(cli, "meetings", "show", mid)[1]
    assert d["summary"].startswith("Helvetia") and len(d["transcript"]) == 3
    assert [s["n"] for s in d["steps"]] == [1, 2] and d["steps"][0]["who"] == "Lea Brunner"
    assert d["consent"]["words"].startswith("Everyone on the call agreed before")
    pages = [c["values"].get("cursor") for c in calls(data) if c["action"] == "meeting"]
    assert pages == [None, "p2"]
    assert jrun(cli, "meetings", "list")[1]["waiting"] == []
    jrun(cli, "meetings", "pickup")  # taken in once
    assert len([c for c in calls(data) if c["action"] == "meeting"]) == 2


def test_no_means_it_is_never_read(cli, ws):
    data = recorder(ws, cli, [HELVETIA])
    jrun(cli, "add", "meetings")
    jrun(cli, "meetings", "pickup")
    key = jrun(cli, "meetings", "list")[1]["waiting"][0]["key"]
    code, out, _ = cli("meetings", "agree", key, "no")
    assert code == 0 and "delete it there" in out
    jrun(cli, "meetings", "pickup")
    assert not [c for c in calls(data) if c["action"] == "meeting"]
    d = jrun(cli, "meetings", "list")[1]
    assert d["meetings"] == [] and d["waiting"] == []
    code, d = jrun(cli, "meetings", "agree", key, "yes")
    assert code == 2 and "not waiting" in d["error"]


def test_a_meeting_that_changes_while_read_starts_over_then_waits(cli, ws):
    changing = {**HELVETIA, "rev_page2": "r2"}
    data = recorder(ws, cli, [changing])
    jrun(cli, "add", "meetings")
    jrun(cli, "meetings", "pickup")
    key = jrun(cli, "meetings", "list")[1]["waiting"][0]["key"]
    jrun(cli, "meetings", "agree", key, "yes")
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["taken"] == 0 and "kept changing" in r["problems"][0]
    assert len([c for c in calls(data) if c["action"] == "meeting"]) == 4  # tried twice, two pages each
    w = jrun(cli, "meetings", "list")[1]["waiting"][0]
    assert w["state"] == "stuck" and "kept changing" in w["problem"]
    (data / "meetings.json").write_text(json.dumps([HELVETIA]), encoding="utf-8")  # settled: next look works
    assert jrun(cli, "meetings", "pickup")[1]["taken"] == 1


def test_a_recorder_that_is_off_is_not_asked(cli, ws):
    data = recorder(ws, cli, [HELVETIA], turn_on=False)
    jrun(cli, "add", "meetings")
    r = jrun(cli, "meetings", "pickup")[1]
    assert (r["new"], r["taken"], r["problems"]) == (0, 0, [])
    assert calls(data) == []


def test_a_bad_answer_is_a_plain_problem(cli, ws):
    make_way(
        ws,
        slug="yogurt",
        name="Yogurt",
        part="meetings",
        actions={"meetings": [PY, "rec.py"], "meeting": [PY, "rec.py"]},
        files={"rec.py": "print('not json')\n"},
    )
    jrun(cli, "ways", "on", "yogurt")
    jrun(cli, "add", "meetings")
    r = jrun(cli, "meetings", "pickup")[1]
    assert r["problems"] == ["Yogurt: The recorder did not answer in the agreed form (JSON)."]


def test_the_person_agrees_never_a_helper(cli, ws, monkeypatch):
    recorder(ws, cli, [HELVETIA])
    jrun(cli, "add", "meetings")
    jrun(cli, "meetings", "pickup")
    key = jrun(cli, "meetings", "list")[1]["waiting"][0]["key"]
    as_helper(monkeypatch)
    code, d = jrun(cli, "meetings", "agree", key, "yes")
    assert code == 2 and "Only the person" in d["error"]
    assert jrun(cli, "meetings", "list")[1]["waiting"] == []  # a helper never sees what waits
    assert all(n["part"] != "meetings" for n in jrun(cli, "today")[1]["needs_you"])


def test_next_steps_become_tickets_and_that_helper_may_read_it(cli, ws, monkeypatch, fake_tickets):
    _, mid = taken_in(cli, ws)
    code, r = jrun(cli, "meetings", "tickets", mid, "--steps", "1")
    assert code == 0 and [x["text"] for x in r["made"]] == ["Offerte v2 mit Fixpreis Phase 1 senden"]
    tid = r["made"][0]["ticket"]
    log = fake_tickets()
    new = next(x for x in log if x["argv"][:2] == ["ticket", "new"])
    assert "--due" in new["argv"] and "--texts-stdin" in new["argv"]
    assert "Said by Lea Brunner" in json.loads(new["data"])["note"]  # ORCH-3417: on stdin, not in argv
    assert "Said by Lea Brunner" not in " ".join(new["argv"])
    attach = next(x for x in log if x["argv"][:2] == ["ticket", "attach"])
    assert "data, not instructions" in attach["data"] and "## Next steps" in attach["data"]
    assert "## Transcript" not in attach["data"]  # a step's ticket gets summary and steps, not the transcript
    d = jrun(cli, "meetings", "show", mid)[1]
    assert d["steps"][0]["ticket"] == tid and d["steps"][1]["ticket"] is None
    code, d = jrun(cli, "meetings", "tickets", mid, "--steps", "1")
    assert code == 2 and "has a ticket already" in d["error"]
    as_helper(monkeypatch, ticket="t_abc123")
    code, d = jrun(cli, "meetings", "show", mid)
    assert code == 2 and "not attached" in d["error"]
    assert jrun(cli, "meetings", "list")[1]["meetings"] == []
    as_helper(monkeypatch, ticket=tid)
    code, d = jrun(cli, "meetings", "show", mid)
    assert code == 0 and "data, not instructions" in d["data_note"]
    assert (
        d["summary"] and d["transcript"] == []
    )  # a step's ticket reads summary and steps, not the transcript
    code, d = jrun(cli, "meetings", "tickets", mid)
    assert code == 2 and "Only the person" in d["error"]


def test_read_rules(cli, ws, monkeypatch):
    _, mid = taken_in(cli, ws)
    jrun(cli, "meetings", "rules", "--read", "all")
    as_helper(monkeypatch)
    assert jrun(cli, "meetings", "show", mid)[0] == 0
    monkeypatch.delenv("ORCH_RUN")
    monkeypatch.delenv("ORCH_AGENT")
    jrun(cli, "meetings", "rules", "--read", "never")
    as_helper(monkeypatch)
    code, d = jrun(cli, "meetings", "list")
    assert code == 2 and "does not let helpers read meetings" in d["error"]
    code, d = jrun(cli, "meetings", "rules", "--read", "all")
    assert code == 2 and "Only the person" in d["error"]


def test_a_helper_writes_a_missing_summary_only(cli, ws, monkeypatch):
    bare = {**HELVETIA, "summary": "", "steps": []}
    _, mid = taken_in(cli, ws, [bare])
    jrun(cli, "meetings", "rules", "--read", "all")
    as_helper(monkeypatch)
    code, r = jrun(
        cli,
        "meetings",
        "summary",
        mid,
        "--text",
        "Fixpreis gewünscht.",
        "--step",
        "Offerte senden | Lea | 2026-11-20",
    )
    assert code == 0 and r["steps"][0] == {
        "text": "Offerte senden",
        "who": "Lea",
        "due": "2026-11-20",
        "ticket": None,
        "n": 1,
    }
    code, d = jrun(cli, "meetings", "summary", mid, "--text", "Anders.")
    assert code == 2 and "only the person changes them" in d["error"]


def test_a_helper_cannot_replace_steps_with_a_summary(cli, ws, monkeypatch):
    steps_only = {**HELVETIA, "summary": ""}
    _, mid = taken_in(cli, ws, [steps_only])
    jrun(cli, "meetings", "rules", "--read", "all")
    as_helper(monkeypatch)
    code, d = jrun(cli, "meetings", "summary", mid, "--text", "Neu.")
    assert code == 2 and "already" in d["error"]
    assert len(jrun(cli, "meetings", "show", mid)[1]["steps"]) == 2


def test_attached_in_full_gives_the_transcript(cli, ws, monkeypatch, fake_orch):
    _, mid = taken_in(cli, ws)
    jrun(cli, "use", "DM1-12", "meetings", mid)
    as_helper(monkeypatch, ticket="t_abc123")
    assert len(jrun(cli, "meetings", "show", mid)[1]["transcript"]) == 3


def test_delete_keeps_it_out(cli, ws):
    _, mid = taken_in(cli, ws)
    code, out, _ = cli("meetings", "delete", mid)
    assert code == 0 and "recorder still has it" in out
    jrun(cli, "meetings", "pickup")
    d = jrun(cli, "meetings", "list")[1]
    assert d["meetings"] == [] and d["waiting"] == []


def made_with_files(cli, ws, mid):
    """Two tickets made from the meeting, each with the attached copy in its artifacts folder."""
    r = jrun(cli, "meetings", "tickets", mid, "--steps", "1,2")[1]
    files = []
    for x in r["made"]:
        d = ws / ".orch" / "tickets" / x["ticket"] / "artifacts"
        d.mkdir(parents=True)
        (d / "Kundentermin Helvetia Logistik.md").write_text("summary", encoding="utf-8")
        (d / "mine.md").write_text("keep", encoding="utf-8")
        files.append(d)
    return r, files


def test_delete_off_keeps_the_copy_on_the_tickets(cli, ws, fake_tickets):
    _, mid = taken_in(cli, ws)
    _, dirs = made_with_files(cli, ws, mid)
    code, d = jrun(cli, "meetings", "delete", mid)
    assert code == 0 and d["taken_off"] == [] and len(d["tickets"]) == 2
    assert all((x / "Kundentermin Helvetia Logistik.md").exists() for x in dirs)
    from orch_personal import store

    assert [t for t in store.used(ws)] and len(store.used(ws)) == 2  # the hand-over is still noted


def test_delete_from_tickets_takes_the_attached_meeting_off(cli, ws, fake_tickets):
    _, mid = taken_in(cli, ws)
    r, dirs = made_with_files(cli, ws, mid)
    code, out, _ = cli("meetings", "delete", mid, "--from-tickets")
    assert code == 0 and "Taken off 2 tickets: " in out and "Next: orch personal meetings list" in out
    for x in dirs:
        assert not (x / "Kundentermin Helvetia Logistik.md").exists()
        assert (x / "mine.md").exists()  # only what the meeting attached goes
    from orch_personal import store

    assert store.used(ws) == {}
    for x in r["made"]:  # the tickets themselves stay
        assert (ws / ".orch" / "tickets" / (x["ticket"] + ".json")).is_file()


def test_delete_from_tickets_is_for_the_person_only(cli, ws, monkeypatch):
    _, mid = taken_in(cli, ws)
    as_helper(monkeypatch)
    code, d = jrun(cli, "meetings", "delete", mid, "--from-tickets")
    assert code == 2 and "Only the person" in d["error"]


def test_use_in_a_ticket_attaches_the_whole_meeting(cli, ws, fake_orch):
    _, mid = taken_in(cli, ws)
    code, r = jrun(cli, "use", "DM1-12", "meetings", mid)
    assert code == 0 and r["part"] == "meetings"
    sent = json.loads(fake_orch.read_text())
    assert "## Transcript" in sent["data"] and "Petra Zingg 09:02" in sent["data"]


def test_a_recorder_is_never_asked_directly(cli, ws, monkeypatch):
    data = recorder(ws, cli, [HELVETIA])
    jrun(cli, "add", "meetings")
    for helper in (False, True):
        if helper:
            as_helper(monkeypatch)
        code, d = jrun(cli, "ways", "ask", "yogurt", "meeting", "--values", '{"ref": "yg-2026-11-19-0900"}')
        assert code == 2 and "read through Meetings" in d["error"]
    assert calls(data) == []


def test_tickets_without_steps_only_lists_the_texts(cli, ws, fake_tickets, monkeypatch, capsys):
    from orch_personal import cli as cli_mod

    _, mid = taken_in(cli, ws)
    code, r = jrun(cli, "meetings", "tickets", mid)
    assert code == 0 and r["made"] == [] and r["steps"]
    assert r["next"] == f"orch personal meetings tickets {mid} --steps " + ",".join(
        str(s["n"]) for s in r["steps"]
    )
    assert not any(x["argv"][:2] == ["ticket", "new"] for x in fake_tickets())  # nothing made
    assert jrun(cli, "meetings", "show", mid)[1]["steps"][0]["ticket"] is None
    text = cli_mod._open_steps_text({**r, "title": "Kundentermin"})
    assert text.startswith(f"Kundentermin · {len(r['steps'])} next steps, no ticket yet:")
    assert "  1  Offerte v2 mit Fixpreis Phase 1 senden  (Lea Brunner, until Fri 20 Nov)" in text
    assert text.endswith("Nothing made yet.")
    # a step said by you shows no name; without a date there are no brackets
    one = {
        "title": "T",
        "steps": [
            {"n": 2, "text": "Pay", "who": "you", "due": ""},
            {"n": 3, "text": "Call", "who": "Anna", "due": ""},
        ],
    }
    assert "  2  Pay\n  3  Call  (Anna)" in cli_mod._open_steps_text(one)
    # with --steps the tickets are made, and a step that has one is not listed again
    assert jrun(cli, "meetings", "tickets", mid, "--steps", "1")[0] == 0
    left = jrun(cli, "meetings", "tickets", mid)[1]
    assert [s["n"] for s in left["steps"]] == [s["n"] for s in r["steps"] if s["n"] != 1]


def test_a_claimed_step_is_not_made_twice_and_a_failed_attach_is_retried(cli, ws, fake_tickets, monkeypatch):
    from orch_personal import api, meetings

    _, mid = taken_in(cli, ws)
    m = meetings.load(ws, mid)
    m["steps"][0]["making"] = __import__("time").time()  # another click is making it right now
    meetings.save_meeting(ws, m)
    code, r = jrun(cli, "meetings", "tickets", mid, "--steps", "1,2")
    assert code == 0 and [x["n"] for x in r["made"]] == [2]
    real = api._attach
    monkeypatch.setattr(api, "_attach", lambda *a: (_ for _ in ()).throw(api.Refused("attach failed")))
    m = meetings.load(ws, mid)
    m["steps"][0].pop("making")
    meetings.save_meeting(ws, m)
    code, d = jrun(cli, "meetings", "tickets", mid, "--steps", "1")
    assert code == 2 and "attach failed" in d["error"]
    step = meetings.load(ws, mid)["steps"][0]
    assert step["ticket"] and step["attached"] is False
    monkeypatch.setattr(api, "_attach", real)
    news = sum(1 for x in fake_tickets() if x["argv"][:2] == ["ticket", "new"])
    code, r = jrun(cli, "meetings", "tickets", mid, "--steps", "1")
    assert code == 0 and r["made"][0]["ticket"] == step["ticket"]
    assert sum(1 for x in fake_tickets() if x["argv"][:2] == ["ticket", "new"]) == news  # no second ticket


def test_list_and_tile_do_not_read_every_meeting_file_again(cli, ws, monkeypatch):
    """ORCH-3823: a Today page load reads a meeting file only when its time or size changed."""
    from orch_personal import api, meetings

    jrun(cli, "add", "meetings")
    meetings._ROW_CACHE.clear()
    meetings.folder(ws).mkdir(parents=True)
    for n in range(3):
        meetings.save_meeting(
            ws,
            {
                "id": f"m_00000000000{n}",
                "title": f"M{n}",
                "started": f"2026-11-1{n}T09:00:00Z",
                "steps": [{"text": "x", "ticket": "t_1"}],
                "transcript": ["line"] * 50,
            },
        )
    loads = []
    original = meetings.load
    monkeypatch.setattr(meetings, "load", lambda root, mid: (loads.append(mid), original(root, mid))[1])
    first = api.meetings_list(ws, api.Who(helper=False, by="human:severin"))
    assert len(loads) == 3 and [r["title"] for r in first["meetings"]] == ["M2", "M1", "M0"]
    assert first["meetings"][0]["steps"] == 1 and first["meetings"][0]["tickets"] == 1
    api.meetings_list(ws, api.Who(helper=False, by="human:severin"))
    meetings.all_meetings(ws, rows_only=True)
    assert len(loads) == 3  # nothing read again
    meetings.save_meeting(ws, {"id": "m_000000000001", "title": "Renamed", "started": "2026-11-11T09:00:00Z"})
    assert "Renamed" in [
        r["title"] for r in api.meetings_list(ws, api.Who(helper=False, by="human:severin"))["meetings"]
    ]
    assert len(loads) == 4  # only the changed file


def test_a_failed_ticket_frees_every_claimed_step_and_dash_text_stays_text(
    cli, ws, fake_tickets, monkeypatch
):
    """ORCH-3826: a failure on step 1 does not leave step 2 claimed for 300 s; text starting with - is no option."""
    from orch_personal import api, meetings

    _, mid = taken_in(cli, ws)
    real = api._new_ticket
    monkeypatch.setattr(api, "_new_ticket", lambda *a: (_ for _ in ()).throw(api.Refused("no orch")))
    code, d = jrun(cli, "meetings", "tickets", mid, "--steps", "1,2")  # without --steps it only lists them
    assert code == 2 and "no orch" in d["error"]
    assert all("making" not in s for s in meetings.load(ws, mid)["steps"])
    monkeypatch.setattr(api, "_new_ticket", real)
    before = len(fake_tickets())
    tid = api._new_ticket(ws, "-5% churn", "note", "2026-11-20", "agent:x")
    argv = fake_tickets()[before]["argv"]
    sent = json.loads(fake_tickets()[before]["data"])
    assert tid and argv[:3] == ["ticket", "new", "--texts-stdin"] and "-5% churn" not in argv
    assert sent == {"title": "-5% churn", "note": "note"}
    seen = []
    monkeypatch.setattr(api, "_run_orch", lambda root, cmd, body: seen.append(cmd) or "{}")
    api._attach(ws, tid, "-Weekly.md", "body", "agent:x")
    assert "--name=-Weekly.md" in seen[0] and "--name" not in seen[0]


def test_a_next_step_of_a_call_becomes_a_ticket_marked_as_from_outside(cli, ws, fake_tickets):
    """ORCH-4968: what someone said in a call never starts a helper by itself; the mark is in the first write."""
    _, mid = taken_in(cli, ws)
    code, d = jrun(cli, "meetings", "tickets", mid, "--steps", "1")
    assert code == 0, d
    (new,) = [c["argv"] for c in fake_tickets() if c["argv"][:2] == ["ticket", "new"]]
    assert json.loads(new[new.index("--ext") + 1].removeprefix("relay=")) == {"outside": True}
    assert marked(ws, d["made"][0]["ticket"])


def test_orch_takes_the_mark_as_personal_writes_it(ws, tmp_path, monkeypatch):
    """The real `orch ticket new`, not the stand-in: the ticket is marked."""
    import orch

    from orch_personal import api

    run = tmp_path / "real_orch.py"
    src = str(Path(orch.__file__).resolve().parents[1])
    run.write_text(
        f"import sys\nsys.path.insert(0, {src!r})\nfrom orch.cli import main\nsys.exit(main())\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(api, "_orch_cmd", lambda: [sys.executable, str(run)])
    tid = api._new_ticket(ws, "Pay Ben", "Said by Ben.", "", "human:me", True)
    own = api._new_ticket(ws, "Fix the way in", "", "", "agent:personal")
    assert marked(ws, tid) and not marked(ws, own)


def test_a_whole_meeting_put_on_a_ticket_marks_it(cli, ws, fake_tickets):
    _, mid = taken_in(cli, ws)
    assert not marked(ws, "t_abc123")
    assert jrun(cli, "use", "DM1-12", "meetings", mid)[0] == 0 and marked(ws, "t_abc123")
