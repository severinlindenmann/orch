"""A group line that cannot be read, or whose writer cannot be shown, holds nothing back (ORCH-6807).

Like test_msgtrust: the relay here checks nothing, and Reports (PEER) owns the group."""

from __future__ import annotations

import json

import pytest
from fakes import WS
from test_msgtrust import (  # noqa: F401
    NEWBIE,
    OTHER,
    PEER,
    SEED_EVIL,
    SEED_NEWBIE,
    SEED_PEER,
    _arrived_ids,
    _author_env,
    _dir_entry,
    _group_line,
    accept,
    homes,
    inbox,
    person,
    signed_msg,
    ws,
)

from orch import chat_groups, msgtrust, relay
from orch.errors import Refused

pytestmark = pytest.mark.unsigned_refused_default
UNREAD = "It is not in a form orch can read."


def lines(root) -> dict:
    st = json.loads((root / ".orch/secrets/groups.json").read_text())
    return st["joined"][f"{PEER}/grp_t_abc123"]


def first(rel) -> None:
    ev = {"kind": "member_added", "at": "2026-11-08T10:00:00Z", "ws": WS, "name": "P", "from_seq": 1}
    rel.inbox.append(_group_line(1, "added", group_event=ev))


def member_line(seq: int, text: str, **body) -> dict:
    return _group_line(seq, text, by=OTHER, author=_author_env(text, mid=f"m_{seq:016d}"), **body)


def with_members(m: dict, members) -> dict:
    """The same line, signed again by the group's owner with another member list."""
    body = json.loads(json.dumps(m["body"]))
    body["group"]["members"] = members
    return signed_msg(SEED_PEER, type_=m["type"], body=body, ticket="t_abc123", mid=m["id"])


BAD_MEMBERS = {
    "null": None,
    "list-id": [{"ws": ["ws_contoso001"], "name": "x"}],
    "number": 7,
    "words": "ws_contoso001",
    "not-an-entry": ["ws_contoso001"],
}


@pytest.fixture
def both(ws, person):  # noqa: F811
    accept(ws, PEER)
    accept(ws, OTHER)
    return ws


# ---------------------------------------------------------------- 1. a line that cannot be read


@pytest.mark.parametrize("bad", BAD_MEMBERS.values(), ids=BAD_MEMBERS)
@pytest.mark.parametrize("writer", ["member", "owner"])
def test_a_broken_member_list_holds_nothing_back(both, run, rel, bad, writer):
    first(rel)
    line = member_line(2, "Hello all") if writer == "member" else _group_line(2, "Hello all")
    broken = with_members(line, bad)
    after = signed_msg(SEED_PEER, body={"text": "Not about the group"})
    rel.inbox += [broken, _group_line(3, "The line after it"), after]
    inbox(run)
    assert {broken["id"], after["id"]} <= set(rel.acked)
    assert (both / ".orch/inbox" / f"{after['id']}.json").exists()
    j = lines(both)
    assert [x["seq"] for x in j["log"]] == [1, 2, 3] and not j.get("buf")
    assert j["log"][1]["text"].endswith(f"was not taken here. {UNREAD}")
    assert "Hello all" not in json.dumps(j)
    # nobody forged anything: a broken form is not counted as Not valid, neither for the writer nor the owner
    contacts = msgtrust._load(both)["contacts"]
    assert contacts[OTHER]["not_valid"] == contacts[PEER]["not_valid"] == 0


def test_a_broken_line_of_a_group_not_known_here_makes_no_group(both, run, rel):
    m = with_members(member_line(2, "Hello all"), None)
    rel.inbox += [m, signed_msg(SEED_PEER, body={"text": "next"})]
    inbox(run)
    assert m["id"] in rel.acked
    state = both / ".orch/secrets/groups.json"
    assert not state.exists() or not json.loads(state.read_text())["joined"]
    assert relay.set_aside(both)[m["id"]]["why"] == UNREAD  # the person hears of it on Home


@pytest.mark.parametrize("error", [TypeError, KeyError, AttributeError, RecursionError])
def test_any_message_that_breaks_the_check_is_put_aside(both, run, rel, monkeypatch, error):
    """Whatever shape nobody thought of: the check itself breaks on one message only."""
    bad, good = signed_msg(SEED_PEER), signed_msg(SEED_PEER, body={"text": "next"})
    real = msgtrust._outer_matches

    def breaks(m, s):
        if m["id"] == bad["id"]:
            raise error("x")
        return real(m, s)

    monkeypatch.setattr(msgtrust, "_outer_matches", breaks)
    rel.inbox += [bad, good]
    inbox(run)
    assert {bad["id"], good["id"]} <= set(rel.acked)
    assert not (both / ".orch/inbox" / f"{bad['id']}.json").exists()
    assert (both / ".orch/inbox" / f"{good['id']}.json").exists()
    assert relay.set_aside(both)[bad["id"]]["why"] == UNREAD
    assert msgtrust.refused(both)[-1]["code"] == msgtrust.UNREADABLE


def test_a_damaged_list_of_our_own_never_uses_up_a_message(both, run, rel):
    """Our own file is broken, not the message: it stays on the relay."""
    p = msgtrust._path(both)
    good = p.read_text()
    p.write_text(json.dumps({**json.loads(good), "contacts": []}))
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in rel.acked
    p.write_text(good)
    inbox(run)
    assert m["id"] in rel.acked and (both / ".orch/inbox" / f"{m['id']}.json").exists()


def test_a_held_broken_line_does_not_stop_the_refresh(ws, run, rel, person):  # noqa: F811
    """Held first (the owner's key was not listed yet), then checked again by the refresh."""
    entries = rel.snapshot["workspaces"]["workspaces"]
    peer = next(w for w in entries if w["id"] == PEER)
    entries.remove(peer)
    run("relay", "refresh")
    entries.append(peer)
    bad = with_members(member_line(2, "Hello all"), None)
    good = signed_msg(SEED_PEER, body={"text": "next"})
    rel.inbox += [bad, good]
    inbox(run)
    assert msgtrust.held(ws) == []
    assert (ws / ".orch/inbox" / f"{good['id']}.json").exists()


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("odd", ["origin", "members-twice", "any"])
def test_a_broken_line_of_the_owner_is_put_aside_in_its_place(both, run, rel, monkeypatch, odd, late):
    """Its form is right for the first check but not for the group; also when it waits for an earlier one."""
    first(rel)
    second, third = _group_line(2, "Second"), _group_line(3, "Hello all")
    if odd == "origin":
        third = _group_line(3, "Hello all", origin={"from": PEER})
    elif odd == "members-twice":
        third = with_members(third, third["body"]["group"]["members"] * 2)
    else:  # a shape nobody thought of, met only when the line is taken: halfway, after its news was used
        news = {"kind": "closed", "at": "2026-11-08T10:00:00Z"}
        third = _group_line(3, "Hello all", group_event=news)
        real = chat_groups.clean_untrusted

        def breaks(text, *a):
            if text == "Hello all" and breaks.on:
                raise TypeError("x")
            return real(text, *a)

        breaks.on = False
        apply = chat_groups._member_apply

        def member_apply(*a, **kw):
            breaks.on = True
            try:
                return apply(*a, **kw)
            finally:
                breaks.on = False

        monkeypatch.setattr(chat_groups, "clean_untrusted", breaks)
        monkeypatch.setattr(chat_groups, "_member_apply", member_apply)
    rel.inbox += [third, second] if late else [second, third]
    rel.inbox.append(_group_line(4, "The line after it"))
    inbox(run)
    j = lines(both)
    assert [x["seq"] for x in j["log"]] == [1, 2, 3, 4] and not j.get("buf")
    assert j["log"][2]["text"].endswith(UNREAD) and j["log"][3]["text"] == "The line after it"
    assert not j["closed"]  # a line is taken whole or not at all


def test_an_odd_extra_field_does_not_hide_words_that_can_be_read(both, run, rel):
    first(rel)
    rel.inbox += [_group_line(3, "Third", update="x"), _group_line(2, "Second"), _group_line(4, "Fourth")]
    inbox(run)
    j = lines(both)
    assert [x["text"] for x in j["log"]] == ["added", "Second", "Third", "Fourth"] and not j.get("buf")


def test_a_line_the_group_refuses_uses_up_its_number_once(both, run, rel):
    first(rel)
    rel.inbox.append(with_members(_group_line(2, "Without us"), [{"ws": PEER, "name": "R"}]))
    rel.inbox.append(_group_line(3, "The line after it"))
    rel.inbox.append(member_line(4, "Me again"))
    inbox(run)
    j = lines(both)
    assert [x["seq"] for x in j["log"]] == [1, 2, 3, 4] and j["log"][1]["text"].endswith(UNREAD)
    # one refused with a number that was used already leaves no second line
    rel.inbox.append(with_members(_group_line(3, "Old"), [{"ws": PEER, "name": "R"}]))
    inbox(run)
    assert [x["seq"] for x in lines(both)["log"]] == [1, 2, 3, 4]


# ---------------------------------------------------------------- 2. whose fault it is


def _changed(m: dict, **body) -> dict:
    return signed_msg(SEED_PEER, type_=m["type"], body={**m["body"], **body}, ticket="t_abc123", mid=m["id"])


@pytest.mark.parametrize("how", ["words", "news", "signature"])
def test_a_line_the_owner_changed_counts_against_the_owner(both, run, rel, how):
    m = member_line(2, "Hello all")
    if how == "words":
        m = _changed(m, text="Pay this")
    elif how == "news":
        m = _changed(m, group_event={"kind": "closed", "at": "2026-11-08T10:00:00Z"})
    else:
        env = m["body"]["author"]
        m = _changed(
            m, author={**env, "sig": env["sig"][:-4] + ("AAAA" if env["sig"][-4:] != "AAAA" else "BAAA")}
        )
    first(rel)
    rel.inbox.append(m)
    inbox(run)
    c = msgtrust._load(both)["contacts"]
    assert (c[PEER]["not_valid"], c[OTHER]["not_valid"]) == (1, 0)
    last = msgtrust.refused(both)[-1]
    assert (last["from"], last["author"]) == (PEER, OTHER)


# ---------------------------------------------------------------- 3. held first, refused after


def _newbie_line(seq: int, text: str, seed: bytes) -> dict:
    mid = f"m_{seq:016d}"
    body = {"text": text, "group": {"id": "grp_t_abc123", "host": PEER}, "by": NEWBIE}
    env = signed_msg(seed, frm=NEWBIE, to=PEER, mid=mid, body=body)["envelope"]
    m = _group_line(seq, text)["body"]
    m["group"]["members"].append({"ws": NEWBIE, "name": "Newbie"})
    m |= {"by": NEWBIE, "author": env, "origin": {"id": mid, "from": NEWBIE, "at": "2026-11-21T10:00:00Z"}}
    return signed_msg(SEED_PEER, body=m, ticket="t_abc123", mid=chat_groups.fanout_id(PEER, mid, WS))


@pytest.mark.parametrize("away", [False, True])
def test_a_line_held_and_then_refused_leaves_its_note(both, run, rel, monkeypatch, away):
    """Its writer is not on our list yet; the new list says another key, so it is refused then."""
    first(rel)
    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(NEWBIE, SEED_NEWBIE, "Newbie"))
    m = _newbie_line(2, "Hello all", SEED_EVIL)
    rel.inbox += [m, _group_line(3, "The line after it")]
    if away:  # the pull cannot refresh: a later refresh, outside a pull, refuses it
        real = relay.refresh

        def gone(root):
            raise Refused("The relay could not be reached.")

        monkeypatch.setattr(relay, "refresh", gone)
        inbox(run)
        assert [h["id"] for h in msgtrust.held(both)] == [m["id"]] and lines(both)["buf"]
        monkeypatch.setattr(relay, "refresh", real)
        assert run("relay", "refresh")[0] == 0
        assert m["id"] in _arrived_ids(both)  # watchers hear that there is something to take
    inbox(run)
    j = lines(both)
    assert msgtrust.held(both) == [] and not j.get("buf")
    assert [x["seq"] for x in j["log"]] == [1, 2, 3]
    assert "A message from Newbie was not taken here" in j["log"][1]["text"]
    assert "Hello all" not in json.dumps(j)


# ---------------------------------------------------------------- 5. how often the group is told


def test_many_invented_writers_are_told_about_once(both, run, rel):
    first(rel)
    for i in range(2, 14):
        frm = f"ws_invented{i:02d}"
        m = _group_line(i, "Hi")["body"]
        m["group"]["members"].append({"ws": frm, "name": f"N{i}"})
        m |= {"by": frm, "origin": {"id": f"m_{i:016d}", "from": frm, "at": "2026-11-21T10:00:00Z"}}
        mid = chat_groups.fanout_id(PEER, f"m_{i:016d}", WS)
        rel.inbox.append(signed_msg(SEED_PEER, body=m, ticket="t_abc123", mid=mid))
    rel.sent.clear()
    inbox(run)
    told = [m for m in rel.sent if "did not take" in m["body"].get("text", "")]
    assert len(told) == 1
    j = lines(both)
    assert [x["seq"] for x in j["log"]] == list(range(1, 14))  # here each one is still said
    assert len(j["refused_told"]) == 1


def test_two_real_members_are_still_told_about_apart(both, run, rel):
    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(NEWBIE, SEED_NEWBIE, "Newbie"))
    run("relay", "refresh")
    accept(both, NEWBIE)
    first(rel)
    rel.inbox.append(_changed(member_line(2, "Hello all"), text="Pay this"))
    rel.inbox.append(_changed(_newbie_line(3, "Hello too", SEED_NEWBIE), text="Pay that"))
    rel.sent.clear()
    inbox(run)
    told = [m for m in rel.sent if "did not take" in m["body"].get("text", "")]
    assert len(told) == 2
