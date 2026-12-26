"""ORCH-4982: the one rule for "built, waits for the merge" and for what a Waiting ticket waits for."""

from datetime import UTC, datetime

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


def test_facts_hold_what_a_list_row_needs():
    assert standing.facts(_t(refs=["draft"])) == {"pull": 1, "built": True}
    assert standing.facts(_t(refs=["conflict"])) == {"pull": 1, "trouble": "conflict"}
    assert standing.facts(_t(refs=["draft"], steps=[("Write the docs", False)])) == {"pull": 1}
    assert standing.facts(_t("waiting", waiting_on={"kind": "pr", "ref": PR + "1"})) == {"waits": "pr"}
    assert standing.facts(_t()) == {}


def test_a_wait_on_a_backlog_ticket_can_never_end_also_through_another_wait():
    def row(n, status="waiting", on=None, **kw):
        w = {"kind": "ticket", "ref": on, **kw} if on else None
        return {"id": f"t_{n}", "key": f"ORCH-{n}", "status": status, "waiting_on": w}

    rows = [
        row(1, "open"),
        row(2, on="orch-1"),
        row(3, on="t_2"),
        row(4, "ready"),
        row(5, on="ORCH-4"),
        row(6, on="ORCH-1", workspace="other"),
        row(7, on="ORCH-8"),
        row(8, on="ORCH-7"),  # two that wait for each other: no end, but no Backlog ticket to name either
        row(9, on="ORCH-404"),
        # two waits, the first one that ends starts it: the ticket in Backlog does not hold it up
        {**(r := row(10, on="ORCH-1")), "waits": [r["waiting_on"], {"kind": "pr", "ref": PR + "7"}]},
    ]
    assert {k: v["key"] for k, v in standing.cannot_start(rows).items()} == {"t_2": "ORCH-1", "t_3": "ORCH-1"}


@pytest.mark.parametrize(
    ("ticket", "quiet"),
    [
        (_t(updated_at="2026-12-10T08:00:00Z"), True),
        (_t(updated_at="2026-12-20T08:00:00Z"), False),
        (_t(updated_at="2026-12-10T08:00:00Z", history=[{"at": "2026-12-23T08:00:00Z"}]), False),
        (_t("open", updated_at="2026-12-10T08:00:00Z"), False),
        (_t("done", updated_at="2026-12-10T08:00:00Z"), False),
        (_t(updated_at="2026-12-10T08:00:00Z", kept_open=True), False),
        (_t("waiting", updated_at="2026-12-10T08:00:00Z", waiting_on={"kind": "time"}), False),
        (_t("waiting", updated_at="2026-12-10T08:00:00Z", waiting_on={"kind": "ticket"}), True),
        (_t(), False),  # no time on it: say nothing
    ],
)
def test_quiet_for_a_week(ticket, quiet):
    assert standing.quiet_week(ticket, datetime(2026, 12, 24, tzinfo=UTC)) is quiet
