"""ORCH-4982: the one rule for "built, waits for the merge" and for what a Waiting ticket waits for."""

import pytest

from orch import standing

PR = "https://github.com/o/r/pull/"


def _t(status="ready", refs=(), steps=(), **kw):
    return {
        "id": "t_aaaaaa",
        "status": status,
        "refs": [{"kind": "github-pr", "url": PR + str(i), "status": s} for i, s in enumerate(refs, start=1)],
        "checklist": [{"id": f"c{i}", "text": s, "done": d} for i, (s, d) in enumerate(steps, start=1)],
        **kw,
    }


REVIEWER = "The Reviewer found work missing: pull request #1 is not merged yet. Finish it."


@pytest.mark.parametrize(
    ("ticket", "is_built", "trouble"),
    [
        (_t(refs=["draft"]), True, None),
        (_t("review", ["checks running"], [("Build it", True)]), True, None),
        (_t("active", ["merged", "blocked"], [(REVIEWER, False)]), True, None),
        (_t(refs=["draft"], steps=[("Write the docs", False)]), False, None),  # there is still work
        # a step that only names the pull request is work too; one about the merge is not
        (_t(refs=["draft"], steps=[("Fix the comments on the pull request", False)]), False, None),
        (_t(refs=["draft"], steps=[("Get the pull request merged", False)]), True, None),
        (_t(refs=["checks failed"]), False, "checks"),
        (_t(refs=["draft", "conflict"]), False, "conflict"),
        (_t(refs=["merged"]), False, None),  # nothing waits for the merge any more
        (_t(refs=["closed"]), False, None),
        (_t(), False, None),
        (_t("open", ["draft"]), False, None),  # Backlog is kept for later
        (_t("waiting", ["draft"]), False, None),  # it has its own reason
    ],
)
def test_built_is_an_open_pull_request_with_nothing_left_to_do(ticket, is_built, trouble):
    assert standing.built(ticket) is is_built
    assert standing.pull_trouble(ticket) == trouble


@pytest.mark.parametrize(
    ("on", "reason"),
    [
        ({"kind": "external", "ref": "Too busy: This computer load 1.2", "hold": "watcher"}, "computer"),
        ({"kind": "external", "ref": "No room for helpers", "hold": "limits"}, "other"),
        ({"kind": "external", "ref": "the computer shop calls back"}, "other"),  # a person's own words
        ({"kind": "external", "ref": "could not start", "start": True}, "start"),
        ({"kind": "external", "ref": "sign in", "signin": True}, "signin"),
        ({"kind": "ticket", "ref": "ORCH-1", "on": "review"}, "ticket"),
        ({"kind": "tickets", "ref": "t_aaaaaa"}, "tickets"),
        ({"kind": "pr", "ref": PR + "1"}, "pr"),
        ({"kind": "time", "until": "2027-01-01T08:00:00Z"}, "time"),
        ({"kind": "question", "ref": "q1"}, "other"),
        (None, "other"),
    ],
)
def test_what_a_waiting_ticket_waits_for(on, reason):
    assert standing.wait_reason(_t("waiting", waiting_on=on)) == reason
    assert standing.wait_reason(_t("ready", waiting_on=on)) is None
