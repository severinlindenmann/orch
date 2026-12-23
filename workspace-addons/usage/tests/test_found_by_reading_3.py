"""Bugs found by reading the Usage add-on, third round (ORCH-5225). Each test fails on develop without its fix."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun, switcher_data
from test_routing import _tool_account
from test_sentence import SAID, _limit, _undo, rules, ticket  # noqa: F401  (fixtures)

from orch_usage import page, sentence, store, switching


def _history(ws, now, whats):
    rows = [
        {
            "at": (now - timedelta(minutes=10 * i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "who": store.USAGE,
            "what": what,
            "label": "x",
            "account": None,
        }
        for i, what in enumerate(whats)
    ]
    store.usage_dir(ws).mkdir(parents=True, exist_ok=True)
    store._append_history(ws, rows)


# 1. the warning for many switches never counted a switch another program made: it looked for the words
#    "another program switched back", which the loop has not written since ORCH-612


def test_switches_by_another_program_count_for_the_back_and_forth_warning(ws):
    now = datetime(2026, 11, 18, 18, 0, tzinfo=UTC)
    _history(ws, now, ["switched to x", "another program switched to y"] * 3)
    w = page.switch_flapping(ws, now)
    assert w and w["count"] == 6


def test_the_loop_writes_the_words_the_warning_counts(ws, switcher, cli):
    """The words are checked against what the loop really writes, not against a copy in the test."""
    switcher.use(first=(10.0, 20.0), second=(5.0, 10.0), third=(5.0, 10.0))
    jrun(cli, "list")
    jrun(cli, "switching", "on", "--by", "human:owner")
    at = datetime.now(UTC)
    switching.look(ws, at)  # Usage stays on first: it is the account it put in use
    switcher.use(active=2, first=(10.0, 20.0), second=(5.0, 10.0), third=(5.0, 10.0))  # another program
    switching.look(ws, at + timedelta(seconds=30))
    whats = [r["what"] for r in store.history(ws)]
    outside = [w for w in whats if w.startswith("another program")]
    assert outside and all(w.startswith(page.OUTSIDE_SWITCH) for w in outside)


# 2. the one Usage rules ticket of a workspace was deleted: every rule said in Chat was refused from then on
#    ("Ticket ... doesn't exist"): the core's refusal is another class than Usage's, so it was never caught


def test_a_deleted_usage_rules_ticket_is_made_again(ws, monkeypatch):
    from orch import tickets

    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)
    first = sentence.card_ticket(ws, None)
    tickets.ticket_path(ws, first).unlink()
    second = sentence.card_ticket(ws, None)
    assert second != first and tickets.load(ws, second)["title"] == sentence.TITLE


# 3. one rule whose ticket is gone stopped every other Undo: act_on_answers ended in the core's refusal on every
#    pass of the loop, before it reached the next rule


def test_a_rule_whose_ticket_is_gone_does_not_stop_the_undo_of_another(cli, ws, rules, ticket, monkeypatch):  # noqa: F811
    from orch import tickets

    gone = tickets.create(ws, "Another ticket", "human:owner")["id"]
    code, out = jrun(
        cli, "propose", "--said", "second 50", "--change", "limit second:week:50%", "--ticket", gone
    )
    assert code == 0, out
    code, out = jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)
    assert code == 0, out
    tickets.ticket_path(ws, gone).unlink()
    _undo(ws, ticket, "q1")
    done = sentence.act_on_answers(ws)
    assert [d["state"] for d in done] == ["undone"] and _limit(ws) == 85
    states = {p["ticket"]: p["state"] for p in sentence._read(ws).values()}
    assert states[gone] == "applied"  # its line is gone, and its Undo with it: not looked at on every pass
    assert sentence.act_on_answers(ws) == []


def test_a_line_that_could_not_be_closed_is_closed_on_the_next_pass(cli, ws, rules, ticket, monkeypatch):  # noqa: F811
    """The rule changed since, so the line loses its Undo. When the ticket cannot be written now (busy), Usage
    tries again on its next pass; it used to forget the rule and leave an Undo that did nothing."""
    from orch import tickets
    from orch.errors import Refused as CoreRefused

    jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)
    jrun(cli, "limit", "first", "50%", "--period", "week")
    real = tickets.itself_over

    def busy(*a, **kw):
        raise CoreRefused("The ticket is busy. Try again.")

    monkeypatch.setattr("orch.tickets.itself_over", busy)
    assert sentence.act_on_answers(ws) == []
    (p,) = sentence._read(ws).values()
    assert p["state"] == "live"
    monkeypatch.setattr("orch.tickets.itself_over", real)
    sentence.act_on_answers(ws)
    (p,) = sentence._read(ws).values()
    assert p["state"] == "changed"
    (q,) = tickets.load(ws, ticket)["questions"]
    assert q["itself"].get("over")


# 4. budget.json named a removed or ended credit as an account a helper can still run on, so orch did not hold
#    starts while every subscription was full


def _more(ws):
    return json.loads(switching.budget_path(ws).read_text()).get("more")


def test_the_budget_does_not_name_a_removed_or_ended_credit(cli, fake_switcher, ws):
    fake_switcher.answer(switcher_data(first=(10.0, 20.0), second=(5.0, 10.0), third=(5.0, 10.0)))
    jrun(cli, "list")
    _tool_account(ws, kinds=())
    switching.look(ws)
    assert _more(ws) == [{"account": "Second tool"}]
    p = store.usage_dir(ws) / "accounts.json"
    data = json.loads(p.read_text())
    tool = next(a for a in data["accounts"] if a["label"] == "Second tool")
    tool["credit_ends"] = "2026-01-01T00:00:00Z"  # past its own end
    p.write_text(json.dumps(data))
    switching.look(ws)
    assert _more(ws) is None
    tool.pop("credit_ends")
    tool["removed"] = True
    p.write_text(json.dumps(data))
    switching.look(ws)
    assert _more(ws) is None


# 5. one row Usage cannot read, in a file with no account this workspace sees: every change was refused with
#    "The Usage accounts file could not be read", also the first look that would list the subscriptions


def _accounts_file(ws):
    d = store.ensure(ws)
    d.mkdir(parents=True, exist_ok=True)
    return d / "accounts.json"


def test_one_unreadable_row_does_not_refuse_every_change(cli, fake_switcher, ws):
    p = _accounts_file(ws)
    bad = {"id": "a_broken", "label": "", "type": "api-key"}
    p.write_text(json.dumps({"schema": store.SCHEMA, "accounts": [bad]}))
    code, out = jrun(cli, "list")
    assert code == 0, out
    assert [a["label"] for a in store.load(ws)["accounts"]] == ["first", "second", "TEAMCO"]
    assert bad in json.loads(p.read_text())["accounts"]  # written back as it was


@pytest.mark.parametrize("text", ["{not json", json.dumps({"schema": "other/9", "accounts": []}), "[]"])
def test_a_file_that_cannot_be_read_at_all_still_refuses(cli, fake_switcher, ws, text):
    p = _accounts_file(ws)
    p.write_text(text)
    with pytest.raises(store.Refused, match="could not be read"), store.change(ws):
        pass
    assert p.read_text() == text  # never written over
