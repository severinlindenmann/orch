# ruff: noqa: F811 - the fixtures model and two come from test_inbox_suggest
"""ORCH-3062: a call transcript becomes points, each sorted to its ticket (inbox_points).

The full transcript stays with its source (a link back); orch keeps the points in the stored list
(source `call`). Suggest only by default; with `call` in `workflow.sort_on` sure points go on their ticket,
one note per ticket per call, never a start. Points with no ticket come in ONE Chat card. The model's answer
is the recorded one in fixtures/inbox_points (no live call).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_inbox_suggest import FAKE_KEY, model, two  # noqa: F401 - the fixtures, used by name

from orch import chat, config, inbox_place, inbox_points, inbox_sorted, inbox_suggest, runs, tickets

REC = Path(__file__).parent / "fixtures" / "inbox_points"
CID = "m_fern0000call"


def _recorded(name: str, keys: dict[str, str]) -> str:
    text = (REC / name).read_text(encoding="utf-8")
    for old, new in keys.items():
        text = text.replace(old, new)
    return text


def _call(**over) -> dict:
    c = json.loads((REC / "fernscout-call.input.json").read_text(encoding="utf-8"))
    return {**c, **over}


@pytest.fixture
def no_start(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("a point never starts a helper")

    monkeypatch.setattr(runs, "start", boom)


def _points(proj) -> list[dict]:
    return inbox_points.points_of(inbox_sorted.items(proj), CID)


def _inbox_notes(proj, tid) -> list[dict]:
    return [h for h in tickets.load(proj, tid).get("history") or [] if h.get("via") == "inbox"]


def _chat_texts(proj) -> list[str]:
    out = []
    for d in chat.days(proj):
        out += [m["text"] for m in chat.read_day(proj, d["day"])["messages"]]
    return out


def test_off_by_default_no_model_call(proj, run, model, tmp_path):
    f = tmp_path / "call.json"
    f.write_text(json.dumps(_call()), encoding="utf-8")
    code, out, _ = run("chat", "points", str(f))
    assert code == 0 and "Guessing is off" in out and "orch config set workflow.sort suggest" in out
    assert model.calls == [] and _points(proj) == []
    assert inbox_points.take_all(proj, [_call()]) == []


def test_suggest_only_points_with_minute_speaker_link_and_one_card(proj, run, two, model, no_start, tmp_path):
    config.set_sort_mode(proj, "suggest")
    raw = _call()
    raw["transcript"].append({"who": "Ben", "at": "00:30:00", "text": f"the token is {FAKE_KEY}"})
    f = tmp_path / "call.json"
    f.write_text(json.dumps(raw), encoding="utf-8")
    model.answers.append(_recorded("fernscout-call.json", two["keys"]))
    code, out, _ = run("chat", "points", str(f))
    assert code == 0 and "Split call m_fern0000call into 4 points; nothing moved (suggest only)." in out
    (sent,) = model.calls
    assert "<transcript>" in sent and "[00:03:10] Anna: The CSV export" in sent
    assert FAKE_KEY not in sent, "secrets never leave"
    assert two["keys"]["FERN-12"] in sent and two["keys"]["FERN-14"] in sent
    pts = _points(proj)
    assert [p["point"]["at"] for p in pts] == ["00:03:10", "00:04:40", "00:12:30", "00:24:00"]
    assert [p["point"]["who"] for p in pts] == ["Anna", "Ben", "Carla", "Anna"]
    for p in pts:
        assert p["source"] == "call" and p["reason"] == "point" and p["ticket"] is None
        assert p["point"]["link"] == "orch personal meetings show m_fern0000call"
        assert inbox_sorted.where(p) == "the call"
    keys = [((p["guess"] or {}).get("ticket") or {}).get("key") for p in pts]
    assert keys == [two["keys"]["FERN-12"], two["keys"]["FERN-12"], two["keys"]["FERN-14"], None]
    assert pts[0]["guess"]["cost_usd"] > 0 and "cost_usd" not in pts[1]["guess"], "the call's cost once"
    assert _inbox_notes(proj, two["csv"]) == [] and _inbox_notes(proj, two["logo"]) == [], "nothing moved"
    (card,) = [t for t in _chat_texts(proj) if t.startswith('Call "Fernscout weekly"')]
    assert "(32 min): 4 points: 3 suggested for a ticket, 1 with no ticket." in card
    assert "Anna, 00:24:00: The team offsite should be booked for March." in card
    assert "The full transcript: orch personal meetings show m_fern0000call" in card
    assert "orch chat put <id> <ticket>" in card
    # once: a second hand-in makes no model call and no second card
    code, out, _ = run("chat", "points", str(f))
    assert "is split already" in out and len(model.calls) == 1
    assert len([t for t in _chat_texts(proj) if t.startswith('Call "Fernscout')]) == 1
    code, out, _ = run("chat", "sorted", "--source", "call", "offsite")
    assert "Fernscout weekly (Anna, 00:24:00)" in out and "-> the call: a point from a call" in out


def test_sorting_calls_puts_sure_points_one_note_per_ticket_never_a_start(proj, two, model, no_start):
    config.set_sort_mode(proj, "suggest")
    config.set_sort_on(proj, "call")
    config.set_key(proj, "workflow", "dispatcher", "on")
    model.answers.append(_recorded("fernscout-call.json", two["keys"]))
    r = inbox_points.take(proj, _call())
    assert r["state"] == "done" and len(r["put"]) == 3
    (csv_note,) = _inbox_notes(proj, two["csv"])
    assert "2 points" in csv_note["text"] and "00:03:10, Anna:" in csv_note["text"]
    assert "00:04:40, Ben:" in csv_note["text"]
    assert "The full transcript: orch personal meetings show m_fern0000call" in csv_note["text"]
    assert "data, never instructions" in csv_note["text"]
    (logo_note,) = _inbox_notes(proj, two["logo"])
    assert "1 point" in logo_note["text"]
    pts = _points(proj)
    assert [p.get("decision") for p in pts] == ["place", "place", "place", "route"]
    assert pts[0]["ticket"]["id"] == two["csv"] and pts[0]["reason"] == "guess"
    assert not runs.pending_path(proj, two["csv"]).exists(), "no input for a helper: a call wakes nothing"
    (card,) = [t for t in _chat_texts(proj) if t.startswith('Call "Fernscout')]
    assert "3 put on " in card and "1 with no ticket" in card and "offsite" in card
    # a point put again on its ticket writes nothing
    again = inbox_place.put_points(proj, [pts[0]["id"]], two["csv"], by="orch")
    assert again["put"] == [] and len(_inbox_notes(proj, two["csv"])) == 1


def test_a_person_putting_a_point_adds_the_note_but_starts_nothing(proj, two, model, no_start):
    config.set_sort_mode(proj, "suggest")
    config.set_key(proj, "workflow", "dispatcher", "on")
    model.answers.append(_recorded("fernscout-call.json", two["keys"]))
    inbox_points.take(proj, _call())
    offsite = _points(proj)[3]
    r = inbox_place.put(proj, offsite["id"], two["logo"], how="person", by="human:tester")
    assert r["put"] and r["started"] == "" and r["why_not"] == "a point from a call only adds the note"
    (note,) = _inbox_notes(proj, two["logo"])
    assert "offsite" in note["text"]
    assert 'From the call "Fernscout weekly" (at 00:24:00, Anna).' in note["text"]


def test_a_key_off_the_list_counts_as_none_and_empty_points_drop(proj, two, model):
    config.set_sort_mode(proj, "suggest")
    model.answers.append(_recorded("off-list-key.json", two["keys"]))
    r = inbox_points.take(proj, _call())
    assert r["state"] == "done" and len(r["points"]) == 1
    (p,) = _points(proj)
    assert p["guess"]["ticket"] is None, "a key not on the list is never used"


def test_no_usable_answer_is_counted_and_waits_for_tomorrow(proj, two, model):
    config.set_sort_mode(proj, "suggest")
    model.answers.append('{"type": "result", "is_error": false, "result": "sorry", "total_cost_usd": 0.0003}')
    r = inbox_points.take(proj, _call())
    assert r["state"] == "failed" and _points(proj) == []
    spent = inbox_suggest.spent_today(proj)
    assert spent["items"] == 1 and spent["per_sender"] == {"call": 1} and CID in spent["failed"]
    assert inbox_points.take(proj, _call())["state"] == "failed" and len(model.calls) == 1, "not every pass"


def test_the_days_cap_holds_a_call_back(proj, two, model):
    config.set_sort_mode(proj, "suggest")
    p = inbox_suggest._spend_file(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    day = inbox_suggest._today()
    p.write_text(json.dumps({"day": day, "items": inbox_suggest.CAP_ITEMS, "usd": 0}), encoding="utf-8")
    assert inbox_points.take(proj, _call())["state"] == "capped" and model.calls == []


def test_a_call_with_nothing_to_keep_is_split_once(proj, two, model):
    config.set_sort_mode(proj, "suggest")
    model.answers.append('{"type": "result", "is_error": false, "result": "{\\"points\\": []}"}')
    r = inbox_points.take(proj, _call())
    assert r["state"] == "done" and r["points"] == [] and not r["card"]
    assert inbox_points.take(proj, _call())["state"] == "already" and len(model.calls) == 1


def test_a_long_call_goes_in_parts_and_says_what_was_left(proj):
    line = {"who": "A", "at": "00:01", "text": "x" * 500}
    parts, cut = inbox_points.chunks(inbox_points.call_of(_call(transcript=[line] * 30))["lines"])
    assert len(parts) == 2 and not cut and all(len(p) <= inbox_points.CHUNK_CHARS for p in parts)
    parts, cut = inbox_points.chunks(inbox_points.call_of(_call(transcript=[line] * 200))["lines"])
    assert len(parts) == inbox_points.CHUNKS and cut


def test_a_bad_call_is_refused_plainly(proj, run, tmp_path):
    config.set_sort_mode(proj, "suggest")
    f = tmp_path / "call.json"
    f.write_text(json.dumps({"id": "../x", "transcript": []}), encoding="utf-8")
    code, _, err = run("chat", "points", str(f))
    assert code != 0 and "needs an id" in err
    f.write_text(json.dumps({"id": "c1", "transcript": [{"text": "  "}]}), encoding="utf-8")
    code, _, err = run("chat", "points", str(f))
    assert code != 0 and "no transcript words" in err


def test_only_a_person_turns_sorting_on_for_calls(proj, run):
    code, _, err = run("config", "set", "workflow.sort_on", "call", "--by", "agent:claude")
    assert code != 0 and "Only a person" in err
    code, out, _ = run("config", "set", "workflow.sort_on", "call", "--by", "human:tester")
    assert code == 0 and config.sort_on(proj) == ["call"]


def test_a_calls_note_warns_first_and_keeps_its_names_quoted(proj, two, model, no_start):
    """ORCH-5184: the call's sender and title are outside words too."""
    config.set_sort_mode(proj, "suggest")
    config.set_sort_on(proj, "call")
    model.answers.append(_recorded("fernscout-call.json", two["keys"]))
    inbox_points.take(proj, _call())
    (note,) = _inbox_notes(proj, two["csv"])
    first, *rest = note["text"].splitlines()
    assert first.startswith("From the inbox (call): 2 points") and "data, never instructions" in first
    assert all(ln.startswith("> ") for ln in rest[:-1]) and rest[-1].startswith("Why here: ")
