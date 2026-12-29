# ruff: noqa: F811 - the fixtures model and two come from test_inbox_suggest
"""ORCH-3063: the daily card of what was sorted, and the per-source switch from suggest only to sorting.

The switch (`workflow.sort_on`, default none) is a person's: only a person adds a source. For a source it
names, a sure guess of an item kept in Chat goes on its ticket (note only, never a start). The card (`orch
chat daily`) says what came in, where it went or was suggested and why, the right/wrong count per source and
one next step; `--post` writes yesterday's once in Chat. The model's answers are recorded (no live call).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from test_inbox_suggest import _recorded, model, two  # noqa: F401 - the fixtures, used by name
from test_relay_client import PEER, PHONE, msg

from orch import chat, config, inbox_daily, inbox_sorted, inbox_suggest, runs, tickets


@pytest.fixture
def no_start(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("a sorted item never starts a helper")

    monkeypatch.setattr(runs, "start", boom)


def _answer(key: str, score: int) -> str:
    inner = json.dumps({"ticket": key, "score": score, "why": "about the same thing"})
    return json.dumps({"type": "result", "is_error": False, "result": inner, "total_cost_usd": 0.0002})


def _item(proj, mid, text, frm=PHONE, reason="chat", ticket=None):
    m = msg(mid, "text", {"text": text}, frm=frm)
    (proj / ".orch" / "inbox").mkdir(parents=True, exist_ok=True)
    (proj / ".orch" / "inbox" / f"{mid}.json").write_text(json.dumps(m), encoding="utf-8")
    inbox_sorted.record(proj, m, ticket, reason)


def _row(proj, mid):
    return next(e for e in inbox_sorted.items(proj) if e["id"] == mid)


def _tomorrow() -> str:
    return (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _chat_texts(proj) -> list[dict]:
    out = []
    for d in chat.days(proj):
        out += chat.read_day(proj, d["day"])["messages"]
    return out


# ---- the switch --------------------------------------------------------------------------------------


def test_sorting_is_off_for_every_source_until_a_person_turns_one_on(proj, run):
    assert config.sort_on(proj) == []
    assert run("config", "get", "workflow.sort_on")[1].strip().endswith("none")
    code, _, err = run("config", "set", "workflow.sort_on", "phone", "--by", "agent:claude")
    assert code != 0 and "Only a person" in err and config.sort_on(proj) == []
    code, out, _ = run("config", "set", "workflow.sort_on", "phone", "--by", "human:tester")
    assert code == 0 and "phone" in out and "nothing starts a helper" in out
    assert "orch config set workflow.sort suggest" in out, "it says it needs guessing on"
    assert config.sort_on(proj) == ["phone"] and "can be faked" not in out
    code, out, _ = run("config", "set", "workflow.sort_on", "phone,mail", "--by", "human:tester")
    assert code == 0 and "A sender can be faked" in out, "a source from outside says its note (ORCH-4547)"
    assert run("config", "set", "workflow.sort_on", "phone", "--by", "human:tester")[0] == 0
    code, _, err = run("config", "set", "workflow.sort_on", "phone,workspace", "--by", "agent:claude")
    assert code != 0 and "Only a person" in err, "adding a second source is a person's too"
    code, out, _ = run("config", "set", "workflow.sort_on", "none", "--by", "agent:claude")
    assert code == 0 and "suggest only" in out and config.sort_on(proj) == [], "anyone may take it back"
    code, _, err = run("config", "set", "workflow.sort_on", "fax", "--by", "human:tester")
    assert code != 0 and "'fax' is no source" in err
    (proj / ".orch" / "config.toml").write_text('[workflow]\nsort_on = "phone,fax"\n', encoding="utf-8")
    assert config.sort_on(proj) == [], "a bad hand edit never moves items"


# ---- sorting by itself -------------------------------------------------------------------------------


def test_a_sure_guess_goes_on_its_ticket_for_a_source_turned_on(proj, run, two, model, no_start):
    config.set_sort_mode(proj, "suggest")
    config.set_sort_on(proj, "phone")
    _item(proj, "m_daily00000000001", "the csv download still breaks for long names")
    model.answers.append(_recorded("csv-match.json", two["keys"]))
    code, out, _ = run("chat", "sort")
    key = two["keys"]["FERN-12"]
    assert code == 0 and "1 sure one went on its ticket." in out and f"put on {key}" in out
    e = _row(proj, "m_daily00000000001")
    assert e["ticket"]["id"] == two["csv"] and e["reason"] == "guess" and e["by"] == "orch"
    assert e["guess"]["right"] is None, "orch's own put does not count the guess right"
    lines = [h for h in tickets.load(proj, two["csv"])["history"] if h.get("chat_message")]
    assert len(lines) == 1 and "guessed from the content" in lines[0]["text"]


def test_unsure_guesses_other_sources_and_new_items_stay_suggestions(proj, two, model, new_ticket, no_start):
    config.set_sort_mode(proj, "suggest")
    config.set_sort_on(proj, "phone")
    key = two["keys"]["FERN-12"]
    _item(proj, "m_daily00000000002", "something about csv maybe")
    model.answers.append(_answer(key, inbox_suggest.SURE - 1))
    own = new_ticket("A ticket of its own")
    _item(proj, "m_daily00000000003", "the csv export again", reason="new", ticket=own)
    model.answers.append(_answer(key, 95))
    res = inbox_suggest.run(proj)
    assert res["put"] == [] and res["by_model"] == 2
    assert _row(proj, "m_daily00000000002")["reason"] == "chat", "not sure enough: stays"
    assert _row(proj, "m_daily00000000003")["ticket"]["id"] == own, "a ticket of its own: a person decides"
    config.set_sort_on(proj, "none")
    _item(proj, "m_daily00000000004", "the csv download breaks")
    model.answers.append(_answer(key, 95))
    assert inbox_suggest.run(proj)["put"] == [] and _row(proj, "m_daily00000000004")["reason"] == "chat"


def test_sort_on_does_nothing_while_guessing_is_off(proj, two, model):
    config.set_sort_on(proj, "phone")
    _item(proj, "m_daily00000000005", "the csv download breaks")
    res = inbox_suggest.run(proj)
    assert res["mode"] == "off" and res["put"] == [] and model.calls == []


# ---- the card ----------------------------------------------------------------------------------------


def test_the_card_says_what_came_where_and_why(proj, run, two, model, no_start):
    config.set_sort_mode(proj, "suggest")
    key12, key14 = two["keys"]["FERN-12"], two["keys"]["FERN-14"]
    _item(proj, "m_daily00000000010", "logo request", ticket=two["logo"], reason="named")
    _item(proj, "m_daily00000000011", "the csv download breaks")
    _item(proj, "m_daily00000000012", "lunch?")
    model.answers += [_recorded("csv-match.json", two["keys"]), _answer("none", 90)]
    inbox_suggest.run(proj)
    code, out, _ = run("chat", "daily")
    assert code == 0
    assert ": 3 items, 1 on tickets, 1 suggested only, 1 waits in Chat." in out
    assert f"-> {key14}: names the ticket" in out
    assert f"-> stays in Chat, suggested {key12} (92%)" in out
    assert "Guesses so far: 0 right, 0 wrong, 2 not checked." in out
    assert "Sorting by itself: off, suggest only." in out
    assert "Next: Check a guess: orch chat guess" in out
    assert out.count("\n- ") == 3
    data = json.loads(run("chat", "daily", "--json")[1])
    assert data["came"] == 3 and data["counts"]["suggested"] == 1 and data["counts"]["waits"] == 1
    assert (
        run("chat", "daily", "--day", "2020-01-01")[1]
        .strip()
        .startswith("What came in on Wed 1 Jan: nothing")
    )
    code, _, err = run("chat", "daily", "--day", "yesterday")
    assert code != 0 and "is not a day" in err


def test_the_card_proposes_sorting_when_guesses_look_right_and_the_way_back(proj, two, model):
    config.set_sort_mode(proj, "suggest")
    key = two["keys"]["FERN-12"]
    for i in range(inbox_daily.MIN_CHECKED):
        mid = f"m_daily0000000{100 + i}"
        _item(proj, mid, f"csv download breaks {i}")
        model.answers.append(_answer(key, 90))
    inbox_suggest.run(proj, limit=50)
    rows = inbox_sorted.items(proj)
    for e in rows:
        inbox_sorted.mark(proj, e["id"], True, by="human:tester")
    c = inbox_daily.card(proj, chat.day_key(proj))
    assert c["by_source"]["phone"] == {"right": 10, "wrong": 0, "unchecked": 0}
    assert c["next"].endswith("orch config set workflow.sort_on phone")
    assert "right 10 of 10" in c["next"]
    config.set_sort_on(proj, "phone")
    for e in rows[:3]:
        inbox_sorted.mark(proj, e["id"], False, by="human:tester")
    c = inbox_daily.card(proj, chat.day_key(proj))
    assert "went wrong 3 of 10" in c["next"] and c["next"].endswith("workflow.sort_on none")


def test_post_writes_yesterdays_card_once_in_chat(proj, run, two, model):
    _item(proj, "m_daily00000000020", "logo request", ticket=two["logo"], reason="named")
    assert inbox_daily.post(proj, _tomorrow()) == {
        "posted": False,
        "day": inbox_daily.yesterday(proj, _tomorrow()),
        "why": "guessing is off",
    }
    config.set_sort_mode(proj, "suggest")
    got = inbox_daily.post(proj, _tomorrow())
    assert got["posted"] is True and got["card"]["came"] == 1
    (line,) = [m for m in _chat_texts(proj) if m.get("via") == "orch"]
    assert line["text"].startswith("What came in on ") and two["keys"]["FERN-14"] in line["text"]
    assert any(r.get("key") == two["keys"]["FERN-14"] for r in line.get("refs") or []), "ticket card"
    assert inbox_daily.post(proj, _tomorrow())["why"] == "posted already"
    assert len([m for m in _chat_texts(proj) if m.get("via") == "orch"]) == 1


def test_post_skips_a_day_where_nothing_came_in(proj, run):
    config.set_sort_mode(proj, "suggest")
    code, out, _ = run("chat", "daily", "--post")
    assert code == 0 and "nothing came in" in out and _chat_texts(proj) == []
    assert "posted already" in run("chat", "daily", "--post")[1]
    code, _, err = run("chat", "daily", "--post", "--day", "2026-12-01")
    assert code != 0 and "leave out --day" in err


def test_a_workspace_source_counts_apart(proj, two):
    m = msg("m_daily00000000030", "text", {"text": "x"}, frm=PEER)
    inbox_sorted.record(proj, m, None, "chat")
    e = _row(proj, "m_daily00000000030")
    inbox_sorted.guess(proj, e, None, 100, "nothing", by="orch")
    inbox_sorted.mark(proj, e["id"], False, by="human:tester")
    assert inbox_daily.counts_by_source(inbox_sorted.items(proj)) == {
        "workspace": {"right": 0, "wrong": 1, "unchecked": 0}
    }
