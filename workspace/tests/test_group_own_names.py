"""In a group of another workspace, one we know shows under our own name for it (ORCH-6914).

Like test_group_lines_aside: Reports (PEER) owns the group. It calls the other member "Printshop Nord"; our
own list calls it "Müller print"."""

from __future__ import annotations

import json

import pytest
from fakes import WS
from test_group_lines_aside import both, first, inbox, lines, member_line, with_members  # noqa: F401
from test_msgtrust import (  # noqa: F401
    OTHER,
    PEER,
    SEED_OTHER,
    SEED_PEER,
    _dir_entry,
    _group_line,
    accept,
    homes,
    person,
    ws,
)

from orch import chat_groups

pytestmark = pytest.mark.unsigned_refused_default
THEIRS, OURS = "Printshop Nord", "Müller print"
STRANGE = "ws_strange001"
MEMBERS = [
    {"ws": PEER, "name": "Studio"},
    {"ws": WS, "name": "Pilatus"},
    {"ws": OTHER, "name": THEIRS},
    {"ws": STRANGE, "name": "Florist"},
]


@pytest.fixture
def group(both, run, rel):  # noqa: F811
    """A group of Studio, whom we call "Studio Bern"; the list is fetched as `orch relay refresh` does."""
    rel.snapshot["workspaces"]["workspaces"] = [
        _dir_entry(PEER, SEED_PEER, "Studio Bern"),
        _dir_entry(OTHER, SEED_OTHER, OURS),
    ]
    assert run("relay", "refresh")[0] == 0
    first(rel)
    rel.inbox[-1] = with_members(rel.inbox[-1], MEMBERS)
    inbox(run)
    return both


def said(rel, *msgs) -> None:
    rel.inbox += [with_members(m, MEMBERS) for m in msgs]


def shown(root) -> dict:
    return chat_groups.view(root)["joined"][0]


def test_its_lines_and_the_member_list_carry_our_name(group, run, rel):
    said(rel, member_line(2, f"{THEIRS} brings four lamps"))
    out = inbox(run)
    g = shown(group)
    assert g["log"][-1]["shown"] == OURS
    assert g["log"][-1]["text"] == f"{THEIRS} brings four lamps"  # words are never changed
    assert {m["ws"]: m["name"] for m in g["members"]} == {
        PEER: "Studio Bern", WS: "Pilatus", OTHER: OURS, STRANGE: "Florist",
    }  # fmt: skip
    assert any(f"group Studio Bern - {OURS}: {THEIRS} brings" in str(x.get("note")) for x in out)


def test_orchs_note_about_a_refused_line_carries_our_name_and_the_group_hears_the_owners(group, run, rel):
    rel.sent.clear()
    said(rel, _group_line(2, "Hello all", by=OTHER))  # without what shows whose it is
    heard = " ".join(str(x.get("note")) for x in inbox(run))
    assert f"A message from {OURS} was not taken" in heard and THEIRS not in heard
    text = shown(group)["log"][-1]["text"]
    assert text.startswith(f"A message from {OURS} was not taken here. Studio Bern passed it on")
    assert THEIRS not in text and text.endswith(f"then {OURS} can send it again.")
    told = [m for m in rel.sent if m["to"] == PEER and "did not take" in str(m["body"].get("text"))]
    assert len(told) == 1 and f"from {THEIRS}." in told[0]["body"]["text"]


def test_a_note_that_waited_for_an_earlier_line_carries_our_name_too(group, run, rel):
    said(rel, _group_line(3, "Hello all", by=OTHER), _group_line(2, "First"))
    inbox(run)
    assert shown(group)["log"][-1]["text"].startswith(f"A message from {OURS} was not taken here.")


def test_the_groups_news_carry_our_name(group, run, rel):
    ev = {"kind": "member_left", "at": "2026-11-08T10:00:00Z", "ws": OTHER, "reason": "left"}
    said(rel, _group_line(2, f"{THEIRS} left this group", group_event=ev))
    ev = {"kind": "member_added", "at": "2026-11-08T10:00:00Z", "ws": STRANGE, "name": "Florist"}
    ev["from_seq"] = 3
    said(rel, _group_line(3, "Studio helper added Florist to this group", group_event=ev))
    inbox(run)
    left, added = shown(group)["log"][-2:]
    assert left["text"] == f"{OURS} left this group" and left["event"]["name"] == OURS
    assert added["text"] == "Studio Bern helper added Florist to this group"  # not known here: as told


def test_our_name_is_never_stored_with_the_group_nor_sent(group, run, rel):
    said(rel, member_line(2, "We bring four lamps"), _group_line(3, "Hi", by=OTHER))
    inbox(run)
    chat_groups.say_member(group, PEER, "grp_t_abc123", "Thank you", mentions=[OURS])
    last = [m for m in rel.sent if m["to"] == PEER][-1]
    assert last["body"]["mentions"] == [OTHER]
    assert {m["ws"]: m["name"] for m in last["body"]["group"]["members"]}[OTHER] == THEIRS
    for kept in (rel.sent, lines(group)):
        out = json.dumps(kept, ensure_ascii=False)
        assert OURS not in out and "Studio Bern" not in out


def test_an_at_with_the_owners_name_still_works_and_never_names_two(group):
    j = lines(group)
    names = chat_groups.group_authors.named_both_ways(group, j)
    assert chat_groups.resolve_mentions([THEIRS], names) == [OTHER]
    j["members"][3]["name"] = OURS  # the owner calls a stranger what we call Printshop Nord
    names = chat_groups.group_authors.named_both_ways(group, j)
    assert {m["ws"] for m in names if m["name"] == OURS} == {OTHER, STRANGE}
