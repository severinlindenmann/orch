"""Issue 7511: the helpers of a space get its name, goal and notes in their start text (new, Prepare,
lead), capped and as background, and hear of a change or a move when the conversation goes on."""

import pytest

from orch import runs, spacebrief, spacelead, spaces, tickets

H = "human:tester"
NOTES = "Budget is small.\nMARKER-second-line: we fly from Basel."


@pytest.fixture
def space(proj):
    sp = spaces.create(proj, "World trip", H, goal="Go round once")
    return spaces.set_notes(proj, sp["id"], NOTES, H)


def _ticket(proj, sid=None):
    t = tickets.create(proj, "Check the visas", H, space=sid)
    return tickets.load(proj, t["id"])


def _assert_brief(text):
    for part in ("World trip", "Go round once", "Budget is small.", "MARKER-second-line", "permission"):
        assert part in text


def test_new_start_and_prepare_get_name_goal_and_notes(proj, space):
    t = _ticket(proj, space["id"])
    _assert_brief(runs.fresh_prompt(t, [], proj))
    _assert_brief(runs.prepare_prompt(t, [], proj))


def test_lead_gets_all_the_notes(proj, space):
    tid = spacelead.ensure(proj, space["id"], H)
    _assert_brief(spacelead.prompt(proj, tickets.load(proj, tid)))


def test_no_space_and_finished_space_add_nothing(proj, space):
    assert spacebrief.text(proj, _ticket(proj)) == ""
    t = _ticket(proj, space["id"])
    spaces.finish(proj, space["id"], H)
    assert "MARKER" not in runs.fresh_prompt(tickets.load(proj, t["id"]), [], proj)


def test_long_notes_are_capped_and_point_at_the_rest(proj, space):
    spaces.set_notes(proj, space["id"], "x" * 15_000, H)
    part = spacebrief.text(proj, _ticket(proj, space["id"]))
    assert len(part) <= spacebrief.CAP
    assert f"orch space show {space['id']} --json" in part


def test_the_persons_new_words_keep_their_room(proj, space):
    spaces.set_notes(proj, space["id"], "x" * 15_000, H)
    t = _ticket(proj, space["id"])
    plain = _ticket(proj)

    def item(i, words):
        return {"id": f"i{i}", "by": H, "kind": "event", "text": words, "at": tickets.now()}

    items = [item(0, "LAST-WORDS")]
    for full in (11_000, 11_900):
        while len(runs.fresh_prompt(plain, items, proj)) < full - 100:
            items.insert(0, item(len(items), "w" * 60))
        assert "LAST-WORDS" in runs.fresh_prompt(t, items, proj)


def _resume(proj, tid):
    return runs.resume_prompt(tickets.load(proj, tid), [], tickets.now(), "claude", proj)


def _told(proj, tid, session="s1"):
    """A helper's conversation `session` was started on the ticket and told."""
    tickets.record_session(proj, tid, "claude", session, runs.host())
    spacebrief.remember(proj, tickets.load(proj, tid), "claude", session)


def test_a_continued_helper_hears_only_of_a_change(proj, space):
    tid = _ticket(proj, space["id"])["id"]
    _told(proj, tid)
    assert "MARKER" not in _resume(proj, tid)
    spaces.set_notes(proj, space["id"], "NEW-NOTE", H, add=True)
    text = _resume(proj, tid)
    assert "changed" in text and "NEW-NOTE" in text


def test_a_move_and_a_removal_are_told(proj, space):
    tid = _ticket(proj, space["id"])["id"]
    _told(proj, tid)
    other = spaces.create(proj, "Mini game", H, goal="Ship it")
    spaces.set_space_of(proj, tid, other["id"], H, "Moved")
    text = _resume(proj, tid)
    assert "Mini game" in text and "changed" in text and "MARKER" not in text
    _told(proj, tid)
    spaces.set_space_of(proj, tid, None, H, "Taken out")
    assert spacebrief.GONE in _resume(proj, tid)


def test_the_start_remembers_what_it_told(proj, space):
    tid = _ticket(proj, space["id"])["id"]
    runs.plan(proj, tid, agent="claude", tell=False)  # only shown: nothing was told
    assert "MARKER" in _resume(proj, tid)
    p = runs.plan(proj, tid, agent="claude")
    assert "MARKER-second-line" in p["prompt"]
    tickets.record_session(proj, tid, "claude", p["session"], runs.host())
    assert "MARKER" not in _resume(proj, tid)


def test_an_older_conversation_picked_again_hears_what_changed_since(proj, space):
    tid = _ticket(proj, space["id"])["id"]
    _told(proj, tid, "old")
    spaces.set_notes(proj, space["id"], "NEW-NOTE", H)
    _told(proj, tid, "new")
    tickets.record_session(proj, tid, "claude", "old", runs.host())
    assert "NEW-NOTE" in _resume(proj, tid)
