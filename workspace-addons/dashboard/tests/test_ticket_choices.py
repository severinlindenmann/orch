"""ORCH-6421: New ticket asks orch to choose what fits; the person takes out or adds on the ticket."""

import json
import time
import urllib.error
import urllib.request

import pytest

from .test_act import acts, calls, post


def _wait(act_orch, want, secs=10):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        got = [c for c in calls(act_orch) if want in c]
        if got:
            return got
        time.sleep(0.05)
    return []


def test_a_new_ticket_with_choose_is_made_at_once_and_set_up_behind_it(act_server, act_orch):
    f = act_orch  # this orch answers a new ticket with its id
    f.write_text(f.read_text().replace('"--epic" in a', '"--choose" in a'))
    code, text, _ = post(act_server, {"op": "ticket.new", "args": {"title": "Party", "choose": True}})
    assert code == 200, text
    new = next(c for c in acts(act_orch) if c[:2] == ["ticket", "new"])
    assert "--choose" in new
    got = _wait(act_orch, "--fill")  # ORCH-7021: and started for the person when the page does not do it
    assert len(got) == 1 and got[0][:5] == ["ticket", "choices", "t_epic001", "--fill", "--start"]
    assert got[0][got[0].index("--by") + 1].startswith("human:")


def test_without_choose_nothing_is_set_up(act_server, act_orch):
    assert post(act_server, {"op": "ticket.new", "args": {"title": "Party"}})[0] == 200
    new = next(c for c in acts(act_orch) if c[:2] == ["ticket", "new"])
    assert "--choose" not in new and not _wait(act_orch, "--fill", 0.5)


def test_taking_out_and_adding_are_one_command_each(act_server, act_orch):
    for out, flag in ((True, "--take-out=publish.answers"), (False, "--add=publish.answers")):
        args = {"ticket": "t_abcdef", "id": "publish.answers", "out": out}
        assert post(act_server, {"op": "ticket.choices", "args": args})[0] == 200
        last = [c for c in acts(act_orch) if c[:2] == ["ticket", "choices"]][-1]
        assert last[2] == "t_abcdef" and flag in last


def test_a_wait_is_told_to_the_computer(act_server, act_orch):
    """ORCH-7021"""
    for hold in ("person", "edit", "off"):
        args = {"ticket": "t_abcdef", "hold": hold}
        assert post(act_server, {"op": "ticket.choices", "args": args})[0] == 200
        assert f"--hold={hold}" in [c for c in acts(act_orch) if c[:2] == ["ticket", "choices"]][-1]


def test_putting_a_guess_right_is_one_command(act_server, act_orch):
    args = {"ticket": "t_abcdef", "was": "About 40 people", "to": "--take-out=x"}
    assert post(act_server, {"op": "ticket.choices", "args": args})[0] == 200
    last = [c for c in acts(act_orch) if c[:2] == ["ticket", "choices"]][-1]
    assert "--change=About 40 people" in last and "--to=--take-out=x" in last


@pytest.mark.parametrize(
    "args",
    [
        {"ticket": "t_abcdef", "was": "About 40 people"},
        {"ticket": "t_abcdef", "was": "About 40 people", "to": " "},
        {"ticket": "t_abcdef", "was": "About 40 people", "to": "x" * 401},
        {"ticket": "t_abcdef", "was": "About 40 people", "to": "50", "id": "publish.link"},
        {"ticket": "t_abcdef", "id": "--fill", "out": True},
        {"ticket": "t_abcdef", "id": "publish.answers\n", "out": True},
        {"ticket": "t_abcdef", "id": "publish.answers", "out": "yes"},
        {"ticket": "t_abcdef", "id": "publish.answers"},
        {"ticket": "t_abcdef", "hold": "--start"},
        {"ticket": "t_abcdef", "hold": "off", "id": "publish.answers"},
        {"ticket": "--all", "id": "publish.answers", "out": True},
        {"ticket": "t_abcdef", "id": "publish.answers", "out": True, "ask": "x"},
    ],
)
def test_anything_else_is_refused(act_server, act_orch, args):
    assert post(act_server, {"op": "ticket.choices", "args": args})[0] == 400
    assert not [c for c in acts(act_orch) if c[:2] == ["ticket", "choices"]]


def test_the_page_reads_what_this_workspace_offers(act_server):
    rows = json.load(urllib.request.urlopen(act_server + "/api/choices", timeout=10))
    ids = [r["id"] for r in rows]
    assert "way.table" in ids and not [i for i in ids if i.startswith(("publish.", "relay."))]
    assert all(set(r) <= {"id", "name", "say", "yes"} for r in rows)


@pytest.mark.real_signin
def test_the_offers_need_the_sign_in(act_server):
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(act_server + "/api/choices", timeout=10)
    assert e.value.code == 401
