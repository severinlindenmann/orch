"""ORCH-2581: Keep open marks a ticket that stays open for good (a role kept by hand). The Tickets page
shows it under Ongoing, beside the tickets the automation repeats."""

import json

import pytest

from orch import tickets
from orch.errors import Refused


def read(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


def test_no_field_means_off(proj, new_ticket, validate):
    tid = new_ticket("Dashboard tester")
    t = read(proj, tid)
    validate(t)
    assert "kept_open" not in t
    assert not tickets.kept_open(t)
    assert not tickets.kept_open({"id": "t_abcdef", "kept_open": "yes"})  # only true counts


def test_edit_sets_shows_and_clears_it(proj, run, new_ticket, validate):
    tid = new_ticket("Dashboard tester")
    code, out, err = run("ticket", "edit", tid, "--keep-open", "yes", "--by", "human:tester")
    assert code == 0, err
    t = read(proj, tid)
    validate(t)
    assert t["kept_open"] is True
    assert tickets.KEPT_OPEN_ON in [h["text"] for h in t["history"]]
    code, out, _ = run("ticket", "show", tid)
    assert "Kept open" in next(line for line in out.splitlines() if "I review the result:" in line)
    code, out, err = run("ticket", "edit", tid, "--keep-open", "no", "--by", "human:tester")
    assert code == 0, err
    t = read(proj, tid)
    validate(t)
    assert "kept_open" not in t  # off is stored as no field
    assert t["history"][-1]["text"] == tickets.KEPT_OPEN_OFF
    code, out, _ = run("ticket", "show", tid)
    facts = next(line for line in out.splitlines() if "I review the result:" in line)
    assert "Kept open" not in facts  # the facts line drops it (the history still says it was kept)


def test_same_value_again_writes_nothing(proj, new_ticket):
    tid = new_ticket("Dashboard tester")
    tickets.set_kept_open(proj, tid, True, "human:tester")
    rev = read(proj, tid)["revision"]
    tickets.set_kept_open(proj, tid, True, "human:tester")
    assert read(proj, tid)["revision"] == rev
    tickets.set_kept_open(proj, tid, False, "human:tester")
    rev = read(proj, tid)["revision"]
    tickets.set_kept_open(proj, tid, False, "human:tester")
    assert read(proj, tid)["revision"] == rev


def test_a_stale_revision_is_refused(proj, new_ticket):
    tid = new_ticket("Dashboard tester")
    rev = read(proj, tid)["revision"]
    tickets.edit(proj, tid, "Dashboard tester daily", "human:tester", {})
    with pytest.raises(Refused):
        tickets.set_kept_open(proj, tid, True, "human:tester", rev)
    assert "kept_open" not in read(proj, tid)


def test_edit_with_nothing_names_the_flag(run, new_ticket):
    tid = new_ticket("Dashboard tester")
    code, _, err = run("ticket", "edit", tid)
    assert code == 2
    assert "--keep-open" in err


def test_repeats_reads_the_automation_repeat():
    assert tickets.repeats({"ext": {"automation": {"recurring": True, "paused": True}}})
    assert not tickets.repeats({"ext": {"automation": {"recurring": False}}})
    assert not tickets.repeats({"ext": {}})
    assert not tickets.repeats({"ext": "broken"})
    assert not tickets.repeats({})


def test_repeat_view_gives_the_page_only_plain_facts():
    auto = {
        "recurring": True,
        "cron": "*/5 * * * *",
        "tz": "Europe/Zurich",
        "next_run": "2026-11-30T06:25:00Z",
        "paused": False,
        "group": {"x": "y"},
        "acted": ["q1"],
    }
    assert tickets.repeat_view({"ext": {"automation": auto}}) == {
        "cron": "*/5 * * * *",
        "tz": "Europe/Zurich",
        "next_run": "2026-11-30T06:25:00Z",
        "paused": False,
    }
    assert tickets.repeat_view({"ext": {"automation": {"recurring": True, "paused": True, "cron": 5}}}) == {
        "paused": True
    }
    assert tickets.repeat_view({"ext": {"automation": {"recurring": False}}}) is None
