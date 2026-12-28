import json

import pytest
from conftest import add_ticket, calls, runs_started

from orch_automation.actions import Bad, act
from orch_automation.cli import main


def ext(ws, tid):
    return json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text()).get("ext", {}).get("automation")


def sched(ws):
    return add_ticket(ws, "t_rec00001", ext={"automation": {"recurring": True, "cron": "0 8 * * *"}})


def test_off_on_toggle(ws):
    sched(ws)
    act(ws, "off", "t_rec00001")
    assert ext(ws, "t_rec00001")["paused"] is True
    act(ws, "toggle", "t_rec00001")
    assert ext(ws, "t_rec00001")["paused"] is False


def test_run_now_starts_one_run(ws):
    sched(ws)
    act(ws, "run", "t_rec00001")
    assert runs_started(ws) == ["t_rec00001"]


def test_delete_removes_the_schedule_and_keeps_the_ticket(ws):
    sched(ws)
    assert act(ws, "delete", "t_rec00001")["deleted"] is True
    assert ext(ws, "t_rec00001") is None  # the key is gone
    assert any(c["args"][:2] == ["ext", "unset"] and "--if-revision" in c["args"] for c in calls(ws))
    t = json.loads((ws / ".orch" / "tickets" / "t_rec00001.json").read_text())
    assert t["title"] and t["history"]  # ticket and history stay
    from orch_automation.cli import describe

    assert describe(ws) == []


@pytest.mark.parametrize("verb,target", [("rm", "t_rec00001"), ("on", "../x"), ("on", "t_nothere1")])
def test_bad_requests_are_refused(ws, verb, target):
    sched(ws)
    with pytest.raises(Bad):
        act(ws, verb, target)
    assert not [c for c in calls(ws) if c["args"][:1] == ["ext"]]


def test_cli_act(ws, capsys):
    sched(ws)
    assert main(["--dir", str(ws), "act", "off", "t_rec00001", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["paused"] is True
    assert main(["--dir", str(ws), "act", "on", "t_bad", "--json"]) == 2


def test_on_sets_paused_false(ws):
    sched(ws)
    act(ws, "off", "t_rec00001")
    act(ws, "on", "t_rec00001")
    assert ext(ws, "t_rec00001")["paused"] is False


def test_run_now_works_on_a_ticket_without_a_schedule(ws):
    add_ticket(ws, "t_plain001")
    assert act(ws, "run", "t_plain001")["result"] == "started"
    assert runs_started(ws) == ["t_plain001"]
    with pytest.raises(Bad):
        act(ws, "off", "t_plain001")  # nothing to switch


def test_stale_revision_is_refused(ws, monkeypatch):
    from orch_automation import orchcli

    t = sched(ws)
    stale = {**t, "revision": 0}
    monkeypatch.setattr(orchcli, "tickets", lambda root: [stale])
    monkeypatch.setattr(orchcli, "ticket", lambda root, tid: stale)
    with pytest.raises(Bad, match="Try again"):
        act(ws, "off", "t_rec00001")
    assert "paused" not in ext(ws, "t_rec00001")


def test_list_shows_a_paused_repeat_as_off(ws, capsys):
    add_ticket(ws, "t_rec00001", ext={"automation": {"recurring": True, "cron": "0 8 * * *", "paused": True}})
    from orch_automation.cli import describe

    (row,) = describe(ws)
    assert row["at"] is None and row["off"] is True
    assert main(["--dir", str(ws), "list"]) == 0
    assert "off" in capsys.readouterr().out


def test_list_keeps_a_repeat_whose_ticket_was_accepted(ws):
    """The list and the scheduler agree: an accepted (done) ticket that repeats still runs, so it is listed;
    a plain done ticket and a dropped repeat are not (report r-1116-2116-ws)."""
    rec = {"automation": {"recurring": True, "cron": "*/15 * * * *"}}
    add_ticket(ws, "t_rec00001", status="done", ext=rec)
    add_ticket(ws, "t_rec00002", status="dropped", ext=rec)
    add_ticket(ws, "t_done0001", status="done")
    from orch_automation.cli import describe
    from orch_automation.loop import scheduled
    from orch_automation.orchcli import tickets

    assert [r["ticket"] for r in describe(ws)] == ["t_rec00001"]
    assert [t["id"] for t in tickets(ws) if scheduled(t)] == ["t_rec00001"]


def test_list_says_the_repeat_in_plain_words_with_local_time_and_zone(ws, capsys, set_tz):
    set_tz("Europe/Zurich")
    add_ticket(
        ws, "t_rec00002", ext={"automation": {"recurring": True, "cron": "0 8 * * 1", "tz": "Europe/Zurich"}}
    )
    assert main(["--dir", str(ws), "list"]) == 0
    out = capsys.readouterr().out
    assert "Mondays at 08:00, next " in out and "* *" not in out and "Z " not in out
    assert out.split("next ")[1].split("  ")[0].split()[-1].isalpha()  # a zone name, not a UTC stamp


def test_act_accepts_by_and_passes_it_to_every_orch_call(ws, capsys):
    """The add-on act contract: `act <verb> --by <actor> --json -- <ticket>` (the dashboard sends exactly this)."""
    sched(ws)
    me = "human:lume"
    for verb in ("toggle", "run", "delete"):
        assert main(["--dir", str(ws), "act", verb, "--by", me, "--json", "--", "t_rec00001"]) == 0, verb
        assert "error" not in json.loads(capsys.readouterr().out)
    writes = [c for c in calls(ws) if c["args"][:1] in (["ext"], ["run"])]
    assert [c["args"][:2] for c in writes] == [
        ["ext", "set"],
        ["run", "start"],
        ["ext", "set"],
        ["ext", "unset"],
    ]
    assert {c["by"] for c in writes} == {me}


def test_act_without_by_is_recorded_as_the_scheduler(ws):
    sched(ws)
    act(ws, "off", "t_rec00001")
    assert [c["by"] for c in calls(ws) if c["args"][:2] == ["ext", "set"]] == ["agent:automation"]


def test_run_now_records_last_run_and_the_view_shows_it(ws):
    from datetime import UTC, datetime

    from orch_automation.cron import parse
    from orch_automation.orchcli import tickets
    from orch_automation.view import _schedules

    sched(ws)
    before = datetime.now(UTC)
    act(ws, "run", "t_rec00001")
    last = parse(ext(ws, "t_rec00001")["last_run"])
    assert last and before.replace(microsecond=0) <= last <= datetime.now(UTC)
    row = _schedules(tickets(ws), datetime.now(UTC))[0]
    assert row["cells"]["last"] == f"Started \u00b7 {last.astimezone():%a %H:%M}"


def test_run_now_without_a_schedule_writes_no_ext(ws):
    add_ticket(ws, "t_plain001")
    act(ws, "run", "t_plain001")
    assert ext(ws, "t_plain001") is None


def test_repeat_button_sets_schedule_and_actor(ws):
    add_ticket(ws, "t_plain001")
    result = act(ws, "repeat", "t_plain001", by="human:tester", value="every day at 9")
    assert result["ticket"] == "t_plain001"
    assert ext(ws, "t_plain001")["cron"] == "0 9 * * *"
    assert [c["by"] for c in calls(ws) if c["args"][:2] == ["ext", "set"]] == ["human:tester"]


@pytest.mark.parametrize(
    "saved, kept",
    [
        ({"tz": "America/New_York"}, "America/New_York"),  # its own zone, not this computer's
        ({}, "UTC"),  # an old repeat saved without a zone: the zone the scheduler reads it in
    ],
)
def test_save_in_the_repeat_window_keeps_the_repeat_s_own_zone(ws, set_tz, saved, kept):
    """ORCH-1969: Save sends only the plan; a repeat keeps the zone the window named, a new one takes the default."""
    set_tz("Europe/Zurich")
    add_ticket(ws, "t_rec00001", ext={"automation": {"recurring": True, "cron": "0 8 * * 1", **saved}})
    add_ticket(ws, "t_plain001")
    act(ws, "repeat", "t_rec00001", by="human:tester", value="every tuesday 09:00")
    assert ext(ws, "t_rec00001")["cron"] == "0 9 * * 2" and ext(ws, "t_rec00001")["tz"] == kept
    act(ws, "repeat", "t_plain001", by="human:tester", value="every tuesday 09:00")
    assert ext(ws, "t_plain001")["tz"] == "Europe/Zurich"


def test_copy_button_uses_safe_new_and_log(ws, monkeypatch):
    from orch_automation import orchcli

    original = {
        "id": "t_plain001",
        "title": "--title",
        "note": "--note",
        "owner": "Sam",
        "parent": "t_parent1",
        "status": "done",
    }
    monkeypatch.setattr(orchcli, "tickets", lambda root: [original])
    writes = []

    def call(root, *args, **kw):
        writes.append((args, kw))
        return {"id": "t_new0001", "title": original["title"]} if args[:2] == ("ticket", "new") else {}

    monkeypatch.setattr(orchcli, "call", call)
    assert act(ws, "copy", original["id"], by="human:tester")["ticket"] == "t_new0001"
    assert writes[0][0] == ("ticket", "new", "--owner=Sam", "--parent=t_parent1", "--texts-stdin")
    assert json.loads(writes[0][1]["stdin"]) == {"title": "--title", "note": "--note"}  # ORCH-3417: on stdin
    assert writes[1][0][-2:] == ("--", "Copy of t_plain001")


def test_repeat_cli_value_is_required_and_success_is_json(ws, capsys):
    add_ticket(ws, "t_plain001")
    assert main(["--dir", str(ws), "act", "repeat", "--json", "--", "t_plain001"]) == 2
    assert "Say when" in json.loads(capsys.readouterr().out)["error"]
    assert (
        main(["--dir", str(ws), "act", "repeat", "--value=every day at 9", "--json", "--", "t_plain001"]) == 0
    )
    assert json.loads(capsys.readouterr().out)["text"] == "Repeat saved."


def test_copy_creates_an_open_ticket_through_core_cli(ws, tmp_path, monkeypatch):
    pytest.importorskip("cryptography", reason="real core CLI needs cryptography")
    import sys
    from pathlib import Path

    from orch_automation import orchcli

    core = Path(__file__).resolve().parents[3] / "workspace" / "src"
    wrapper = tmp_path / "core-orch"
    wrapper.write_text(
        f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(core)!r})\nfrom orch.cli import main\nmain()\n"
    )
    wrapper.chmod(0o755)
    monkeypatch.setenv("ORCH_BIN", str(wrapper))
    parent = orchcli.call(ws, "ticket", "new", "--", "Parent")
    assert parent and parent["id"]
    source = orchcli.call(
        ws,
        "ticket",
        "new",
        "--owner=Sam",
        "--note=Original note",
        f"--parent={parent['id']}",
        "--",
        "--Original title",
    )
    assert source and source["id"]
    result = act(ws, "copy", source["id"], by="human:tester")
    copied = orchcli.ticket(ws, result["ticket"])
    assert copied["id"] != source["id"] and copied["status"] == "open"
    assert {k: copied[k] for k in ("title", "note", "owner", "parent")} == {
        k: source[k] for k in ("title", "note", "owner", "parent")
    }
    assert copied["history"][1]["text"] == f"Copy of {source['id']}"
    assert all(row["by"] == "human:tester" for row in copied["history"])


@pytest.mark.parametrize("title", ["Küche prüfen", "Launch 🚀"])
def test_copy_keeps_umlauts_and_emoji_when_the_computer_is_not_utf8(ws, title):
    """ORCH-5450: orch reads and prints UTF-8, but the texts went out in the computer's own code page (Windows).
    A new Python in the plain C locale stands in for it: the code page is fixed when Python starts."""
    import os
    import subprocess
    import sys

    add_ticket(ws, "t_plain001", title=title, note=f"Note: {title}")
    code = (
        "import json, locale, sys\n"
        "from pathlib import Path\n"
        "from orch_automation import orchcli\n"
        "from orch_automation.actions import act\n"
        "ws = Path(sys.argv[1])\n"
        "made = act(ws, 'copy', 't_plain001', by='human:tester')['ticket']\n"
        "texts = json.dumps({'title': orchcli.ticket(ws, made)['title']}, ensure_ascii=False)\n"
        "answer = orchcli.call(ws, 'ticket', 'new', '--texts-stdin', stdin=texts)\n"
        "print(json.dumps([locale.getencoding(), made, answer['title']]))\n"
    )
    env = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
    p = subprocess.run(
        [sys.executable, "-c", code, str(ws)],
        check=False,
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert p.returncode == 0, p.stderr
    encoding, made, answered = json.loads(p.stdout)
    assert encoding.lower().replace("-", "") != "utf8"  # else this test proves nothing
    copied = json.loads((ws / ".orch" / "tickets" / f"{made}.json").read_text(encoding="utf-8"))
    assert (copied["title"], copied["note"]) == (title, f"Note: {title}")
    assert answered == title  # orch's answer is read as UTF-8 too


def test_run_now_without_a_helper_says_so_in_plain_words(ws):
    sched(ws)
    (ws / "noagent").write_text("x")
    with pytest.raises(Bad, match="^No helper is set yet. Choose one in Settings, Helper.$"):
        act(ws, "run", "t_rec00001")


def test_start_now_on_a_wake_up_uses_the_wake_up(ws):
    from orch_automation.orchcli import tickets
    from orch_automation.runner import load_state
    from orch_automation.view import _started

    add_ticket(
        ws, "t_once0001", status="waiting", waiting_on={"kind": "time", "until": "2099-01-01T10:00:00Z"}
    )
    act(ws, "run", "t_once0001")
    sub = [c["args"][:3] for c in calls(ws)]
    assert ["wait", "t_once0001", "--clear"] in sub  # the planned time must not start it again
    assert ["ticket", "status", "t_once0001"] == next(a for a in sub if a[:2] == ["ticket", "status"])[:3]
    assert any(a[:2] == ["log", "t_once0001"] for a in sub)
    assert load_state(ws)["t_once0001"]["last_wake"] == "2099-01-01T10:00:00Z"
    t = [x for x in tickets(ws) if x["id"] == "t_once0001"]
    assert [x["id"] for _, x in _started(t, [], load_state(ws))] == ["t_once0001"]
    assert ext(ws, "t_once0001") is None
    assert runs_started(ws) == ["t_once0001"]


def test_start_now_that_failed_leaves_the_wake_up(ws):
    add_ticket(
        ws, "t_once0002", status="waiting", waiting_on={"kind": "time", "until": "2099-01-01T10:00:00Z"}
    )
    (ws / "noagent").write_text("1")
    try:
        act(ws, "run", "t_once0002")
    except Bad:
        pass
    assert not any(c["args"][:3] == ["wait", "t_once0002", "--clear"] for c in calls(ws))


@pytest.mark.parametrize("verb", ["delete", "off", "on"])
def test_a_helper_writing_between_read_and_write_does_not_refuse(ws, monkeypatch, verb):
    """ORCH-1669: Run now starts a helper that writes to the ticket; the next click must still work."""
    from orch_automation import orchcli

    t = sched(ws)
    reads = iter([[{**t, "revision": 0}]])  # the click read the ticket before the helper's write
    real = orchcli.tickets
    monkeypatch.setattr(orchcli, "tickets", lambda root: next(reads, None) or real(root))
    act(ws, verb, "t_rec00001")
    if verb == "delete":
        assert ext(ws, "t_rec00001") is None
    else:
        assert ext(ws, "t_rec00001")["paused"] is (verb == "off")


def test_toggle_on_a_changed_ticket_is_still_refused(ws, monkeypatch):
    from orch_automation import orchcli

    t = sched(ws)
    reads = iter([[{**t, "revision": 0}]])
    real = orchcli.tickets
    monkeypatch.setattr(orchcli, "tickets", lambda root: next(reads, None) or real(root))
    with pytest.raises(Bad, match="Try again"):
        act(ws, "toggle", "t_rec00001")


@pytest.mark.parametrize("verb", ["on", "delete"])
def test_a_refusal_on_a_closed_ticket_names_the_real_reason(ws, verb):
    """#1771: core refuses a helper's change on a closed ticket; the person reads that reason, not "Try again"."""
    t = sched(ws)
    (ws / ".orch" / "tickets" / f"{t['id']}.json").write_text(json.dumps({**t, "status": "done"}))
    (ws / "closed-refuses").touch()
    with pytest.raises(Bad, match="^This ticket is closed, so the agent can't change it.$"):
        act(ws, verb, t["id"])


def test_repeat_off_refused_on_a_closed_ticket_names_the_real_reason(ws, capsys):
    """#1771: `orch automation repeat <t> --off` passes core's own words on."""
    t = sched(ws)
    (ws / ".orch" / "tickets" / f"{t['id']}.json").write_text(json.dumps({**t, "status": "done"}))
    (ws / "closed-refuses").touch()
    assert main(["--dir", str(ws), "repeat", t["id"], "--off", "--json"]) == 2
    out = capsys.readouterr()
    assert "This ticket is closed" in out.out + out.err and "Try again" not in out.out + out.err


def test_a_click_on_a_repeat_the_helper_removed_meanwhile_counts_as_done(ws, monkeypatch):
    """The entry is gone by the time the write is tried again: nothing left to delete or switch, no error."""
    from orch_automation import orchcli

    t = sched(ws)
    (ws / ".orch" / "tickets" / f"{t['id']}.json").write_text(json.dumps({**t, "revision": 2, "ext": {}}))
    reads = iter([[{**t, "revision": 1}]])
    real = orchcli.tickets
    monkeypatch.setattr(orchcli, "tickets", lambda root: next(reads, None) or real(root))
    assert act(ws, "off", t["id"])["paused"] is True
    assert ext(ws, t["id"]) is None  # nothing was written back


def test_only_repeat_and_the_schedule_verbs_take_a_value(ws):
    sched(ws)
    with pytest.raises(Bad, match="Only repeat takes a time"):
        act(ws, "on", "t_rec00001", value="9:00")
    with pytest.raises(Bad, match="200 characters"):
        act(ws, "repeat", "t_rec00001", value="   ")


def test_a_copy_with_a_bad_parent_id_is_refused(ws):
    add_ticket(ws, "t_child001", parent="../../etc")
    with pytest.raises(Bad, match="parent"):
        act(ws, "copy", "t_child001")
    assert not [c for c in calls(ws) if c["args"][:2] == ["ticket", "new"]]


def test_time_limit_is_set_and_removed_for_a_repeat_only(ws):
    sched(ws)
    r = act(ws, "limit", "t_rec00001", value="60")
    assert ext(ws, "t_rec00001")["time_limit"] == 60 and "60 minutes" in r["text"]
    for bad in ("61", "abc", None):
        with pytest.raises(Bad, match="30, 45"):
            act(ws, "limit", "t_rec00001", value=bad)
    act(ws, "limit", "t_rec00001", value="none")
    assert "time_limit" not in ext(ws, "t_rec00001")
    add_ticket(ws, "t_once0009", ext={"automation": {"at": "2026-11-05T08:00:00Z"}})
    with pytest.raises(Bad, match="Only a repeat"):
        act(ws, "limit", "t_once0009", value="60")


def test_quick_check_off_keeps_what_it_watches_and_on_brings_it_back(ws):
    watch = {"branch": "develop"}
    add_ticket(ws, "t_rec00002", ext={"automation": {"recurring": True, "cron": "0 8 * * *"}})
    with pytest.raises(Bad, match="nothing to check yet"):
        act(ws, "quick", "t_rec00002", value="on")
    assert act(ws, "quick", "t_rec00002", value="off")["text"] == "Quick check is already off."
    t = json.loads((ws / ".orch/tickets/t_rec00002.json").read_text())
    t["ext"]["automation"]["when_changed"] = watch
    (ws / ".orch/tickets/t_rec00002.json").write_text(json.dumps(t))
    act(ws, "quick", "t_rec00002", value="off")
    e = ext(ws, "t_rec00002")
    assert "when_changed" not in e and e["when_changed_off"] == watch
    act(ws, "quick", "t_rec00002", value="on")
    e = ext(ws, "t_rec00002")
    assert e["when_changed"] == watch and "when_changed_off" not in e
    with pytest.raises(Bad, match="on or off"):
        act(ws, "quick", "t_rec00002", value="maybe")


def test_a_schedule_change_core_refuses_says_so(ws, monkeypatch):
    from orch_automation import orchcli

    sched(ws)
    monkeypatch.setattr(orchcli, "set_ext", lambda *a, **k: False)
    with pytest.raises(Bad, match="could not be saved"):
        act(ws, "limit", "t_rec00001", value="30")


def test_review_refuses_plainly_when_there_is_nothing_to_allow(ws):
    from orch_automation.actions import review

    assert review(ws, "on", "t_rec00001") == {"target": None, "review": None}
    with pytest.raises(Bad, match="not a ticket id"):
        review(ws, "allow-script", "../x")
    sched(ws)
    with pytest.raises(Bad, match="runs no script"):
        review(ws, "allow-script", "t_rec00001")
    with pytest.raises(Bad, match="runs no script"):
        act(ws, "allow-script", "t_rec00001", value="0" * 64)


def test_act_takes_the_ticket_number_a_person_sees(ws, capsys):
    """The skill says `orch automation act run -- <ticket>`; it refused DM1-12 (full test, 28 Dec), `repeat` takes it."""
    add_ticket(ws, "t_rec00001", key="DM1-12", ext={"automation": {"recurring": True, "cron": "0 8 * * *"}})
    assert main(["--dir", str(ws), "act", "off", "--json", "--", "dm1-12"]) == 0
    assert json.loads(capsys.readouterr().out)["ticket"] == "t_rec00001"
    assert ext(ws, "t_rec00001")["paused"] is True
    assert main(["--dir", str(ws), "act", "off", "--json", "--", "DM1-99"]) == 2
    assert "There is no ticket DM1-99." in json.loads(capsys.readouterr().out)["error"]
