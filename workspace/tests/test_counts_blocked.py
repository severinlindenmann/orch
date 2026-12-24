"""ORCH-3401: one Blocked count. Home's Blocked now card listed a stopped helper login (1) while the
numbers row, Insights and `orch counts` said 0 blocked. counts.blocked is the one source; every surface
reads it. The Home side (card number and "N blocked") is held in the dashboard's homeflow.test.js."""

import json
from datetime import UTC, datetime

from orch import counts, health, usage

CODEX_STOPPED = {
    "name": "codex",
    "label": "Codex",
    "kind": "login",
    "state": "renew",
    "helper": "codex",
    "chosen": True,
}


def _seed_login_block(root):
    """The walk's case: the chosen helper's login stopped (Home: "Your helper's sign-in stopped working.")."""
    other = {**CODEX_STOPPED, "name": "claude", "label": "Claude", "helper": "claude", "chosen": False}
    health.save(root, [CODEX_STOPPED, other], datetime.now(UTC))
    assert health.last(root), "the seeded login check is read back"


def test_a_stopped_login_counts_once_everywhere(proj, run):
    run("init")
    _seed_login_block(proj)
    now = counts.now(proj)
    # the one source: the chosen helper's login counts; a tool this workspace does not run does not
    assert now["blocked"]["count"] == 1
    assert now["blocked"]["items"] == [
        {"kind": "login", "name": "codex", "text": "Your helper's sign-in stopped working."}
    ]
    assert now["stuck"] == 0, "stuck stays the blocked tickets only"
    # orch counts ("the numbers every page shows")
    code, out, _ = run("counts")
    assert code == 0 and "Blocked: 1" in out
    assert json.loads(run("counts", "--json")[1])["blocked"]["count"] == 1
    # Insights' Blocked now tile reads the usage answer's stuck
    assert usage.workspace_usage(proj)["stuck"] == 1


def test_nothing_blocked_is_zero_everywhere(proj, run):
    run("init")
    assert counts.now(proj)["blocked"] == {"count": 0, "items": [], "tickets": []}
    assert "Blocked: 0" in run("counts")[1]
    assert usage.workspace_usage(proj)["stuck"] == 0


def test_blocked_counts_each_thing_once_in_homes_order():
    need = {
        "items": [
            {"ticket": "t1", "question": "q1"},  # a question is Review's, not blocked
            {"ticket": "t2", "question": None, "start": True},
            {"ticket": "t3", "question": None, "stopped": "helper:idle", "row": "core:idle:t3"},
            {"ticket": "t4", "question": None, "stopped": "reviewer:unsure", "row": "core:unsure:t4"},
        ]
    }
    services = [
        {"addon": "dashboard", "running": True},
        {"addon": "sync", "running": False, "idle": True},  # turned off on purpose
        {"addon": "factory", "running": False},
    ]
    rows = [
        {
            "id": "svc:web",
            "source": "services",
            "tone": "bad",
            "text": "Shop preview keeps stopping.",
            "actions": [{"label": "Restart"}],
        },
        {
            "id": "svc:note",
            "source": "services",
            "tone": "warn",
            "text": "A note",
            "actions": [{"label": "x"}],
        },
    ]
    got = counts.blocked(need, ["t3", "t5"], [CODEX_STOPPED], services, rows, {"t5": "quiet"})
    assert [i["kind"] for i in got["items"]] == ["login", "service", "addon", "start", "stopped", "ticket"]
    assert got["count"] == 6 and got["tickets"] == ["t2", "t3", "t5"], "t3 is a stopped row and stuck: once"
    assert got["items"][1]["names"] == ["factory"]
    assert got["items"][-1] == {"kind": "ticket", "ticket": "t5", "why": "quiet"}


def test_login_words_follow_home():
    assert (
        counts._login_words({"label": "GitHub", "state": "unreachable"})
        == "The GitHub login cannot be reached."
    )
    assert counts._login_words({"label": "Wiki connection", "kind": "connection", "state": "renew"}) == (
        "The Wiki connection stopped working."
    )
    assert counts.stopped_logins({"items": [{"state": "works"}, {"state": "soon"}]}) == []
    # ORCH-4858: the word for a login check that waits for the person's click is Allow
    assert counts._login_words({"label": "Team wiki", "state": "unreachable", "approve": "new"}) == (
        "The Team wiki login waits for you to allow it."
    )


def test_a_never_signed_in_login_is_not_signed_in_yet():
    """ORCH-4159 (e2e r12 #4): counts says what Home says for a login that never worked here (ORCH-3402)."""
    never = {**CODEX_STOPPED, "worked": False}
    assert counts._login_words(never) == "Your helper is not signed in yet."
    assert counts._login_words({**never, "worked": True}) == "Your helper's sign-in stopped working."
    assert counts._login_words({**never, "state": "unreachable"}) == "Your helper cannot be reached."
    # another tool keeps its own name (ORCH-4755: only the helper tool is "Your helper")
    github = {"name": "github", "label": "GitHub", "kind": "login", "state": "renew", "worked": True}
    assert counts._login_words(github) == "The GitHub login stopped working."


def test_picking_another_helper_clears_the_old_helpers_block_at_once(proj, run):
    """ORCH-4156 (e2e r12 #2): after the person picked their own helper, the saved login check kept
    codex `chosen: true` until the next background check (up to 15 minutes): Home said Blocked now, New
    ticket's Start was greyed, Settings asked to sign in to Codex. The pick re-marks the saved rows at once.
    """
    run("init")
    assert run("config", "set", "workspace.agent", "codex")[0] == 0
    _seed_login_block(proj)
    assert counts.now(proj)["blocked"]["count"] == 1
    code, _, err = run("config", "agent", "add", "own", "--command", "echo {prompt}")
    assert code == 0, err
    code, _, err = run("config", "set", "workspace.agent", "own")
    assert code == 0, err
    rows = health.last(proj)["items"]
    assert not any(r.get("chosen") for r in rows), rows
    # what Home (blockedLogins), New ticket's Start (helperSignedOut with no helper named) and Settings read
    assert not [r for r in rows if r.get("chosen") and r.get("state") in ("renew", "unreachable")]
    assert counts.now(proj)["blocked"]["count"] == 0
    assert "Blocked: 0" in run("counts")[1]
    # and back: picking codex again marks its row chosen, so its real block shows again at once
    assert run("config", "set", "workspace.agent", "codex")[0] == 0
    assert counts.now(proj)["blocked"]["count"] == 1
