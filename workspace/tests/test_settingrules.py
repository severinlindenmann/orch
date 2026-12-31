"""ORCH-4150: one who-may-change table for `orch config set` and the Settings page.

A helper may only make a `stricter` setting stricter, never changes a `person` setting, and changes a
`helper` setting freely; a person is never refused by the table."""

from __future__ import annotations

import pytest

from orch import config, copy_places, settingrules, tickets

H = ("--by", "agent:helper")
P = ("--by", "human:owner")


def test_every_rule_has_words_and_a_readable_value(proj):
    rows = settingrules.table(proj)
    assert {r["key"] for r in rows} == set(settingrules.RULES)
    for r in rows:
        assert r["who"] in settingrules.WORDS.values()
        assert r["rule"] in (settingrules.PERSON, settingrules.STRICTER, settingrules.HELPER)


@pytest.mark.parametrize(
    "key,wide,narrow",
    [
        ("workspace.auto_max", "5", "1"),
        ("workspace.background_max", "8", "1"),
        ("workspace.live_idle_minutes", "600", "5"),
        ("workflow.prepare_daily_limit", "80", "3"),
        ("github.merge_per_hour", "50", "2"),
        ("workflow.dispatcher_helpers", "8", "1"),
        ("workflow.copies_max", "5", "2"),
    ],
)
def test_helper_may_only_lower_a_number(proj, run, key, wide, narrow):
    code, _, err = run("config", "set", key, wide, *H)
    assert code == 2 and "Only" in err and "raise" in err
    assert run("config", "set", key, narrow, *H)[0] == 0
    assert run("config", "set", key, wide, *P)[0] == 0


def test_only_a_person_sets_the_copy_limit_back_to_automatic(proj, run):
    assert run("config", "set", "workflow.copies_max", "2", *P)[0] == 0
    code, _, err = run("config", "set", "workflow.copies_max", "auto", *H)
    assert code == 2 and "Only a person" in err
    assert config.copies_max_set(proj)
    code, out, _ = run("config", "set", "workflow.copies_max", "auto", *P)
    assert code == 0 and "automatic" in out
    assert not config.copies_max_set(proj)


def test_the_report_says_who_set_the_copy_limit(proj, run):
    assert copy_places.report(proj)["set_by_person"] is None  # no number is set
    assert run("config", "set", "workflow.copies_max", "2", *H)[0] == 0
    d = copy_places.report(proj)
    assert d["number_set"] is True and d["set_by_person"] is False
    assert run("config", "set", "workflow.copies_max", "3", *P)[0] == 0
    assert copy_places.report(proj)["set_by_person"] is True


def test_helpers_at_once_no_limit_is_the_widest(proj, run):
    assert config.live_max(proj) is None
    assert run("config", "set", "workspace.live_max", "3", *H)[0] == 0  # from no limit to 3: stricter
    assert run("config", "set", "workspace.live_max", "none", *H)[0] == 2
    assert run("config", "set", "workspace.live_max", "5", *H)[0] == 2
    assert run("config", "set", "workspace.live_max", "2", *H)[0] == 0
    assert run("config", "set", "workspace.live_max", "none", *P)[0] == 0
    assert config.live_max(proj) is None


@pytest.mark.parametrize(
    "key,on",
    [
        ("diag.report_tickets", "on"),
        ("workflow.reviewer_answers", "on"),
        ("workflow.reviewer_look", "on"),
        ("workflow.sort", "suggest"),
        ("workflow.dispatcher", "on"),
    ],
)
def test_helper_may_only_turn_a_switch_off(proj, run, key, on):
    code, _, err = run("config", "set", key, on, *H)
    assert code == 2 and "Only" in err
    assert run("config", "set", key, on, *P)[0] == 0
    assert run("config", "set", key, "off", *H)[0] == 0


@pytest.mark.parametrize(
    "key,value",
    [("workspace.protected_machines", "shop.example"), ("workspace.ios_builds", "here")],
)
def test_only_a_person_changes_safety_rules(proj, run, key, value):
    code, _, err = run("config", "set", key, value, *H)
    assert code == 2 and "Only a person" in err
    assert run("config", "set", key, value, *P)[0] == 0


def test_use_of_the_weekly_budget_is_a_limit_a_helper_may_only_lower(proj, run):
    """ORCH-5017: Settings > Limits sets it, so the table lists it; the command keeps its own refusal."""
    row = next(r for r in settingrules.table(proj) if r["key"] == "workflow.budget_cap_percent")
    assert row["rule"] == settingrules.STRICTER and row["value"] == 100
    assert run("config", "set", "workflow.budget_cap_percent", "80", *H)[0] == 0
    assert run("config", "set", "workflow.budget_cap_percent", "90", *H)[0] == 2
    assert config.budget_cap_percent(proj) == 80
    assert run("config", "set", "workflow.budget_cap_percent", "90", *P)[0] == 0
    row = next(r for r in settingrules.table(proj) if r["key"] == "workflow.budget_cap_percent")
    assert row["value"] == 90


def test_helper_setting_is_open(proj, run):
    assert run("config", "set", "workflow.decision_first", "on", *H)[0] == 0
    assert config.decision_first_on(proj)


def test_an_agent_in_the_environment_cannot_pass_as_a_person(proj, run, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    code, _, err = run("config", "set", "workspace.auto_max", "9", *P)
    assert code == 2 and "Only a person raises" in err


def test_anything_but_a_plain_lower_value_counts_as_wider(proj):
    """Fails closed: odd digits, words or an empty value never pass as stricter."""
    for v in ("\u0664", "none", "", "default", "-1", "nan", "-inf", "inf"):
        assert settingrules.wider(proj, "workspace.auto_max", v)
    config.set_live_max(proj, "3")
    assert settingrules.wider(proj, "workspace.live_max", "nan")
    for v in ("", "none", "0", "suggest", "true"):
        assert settingrules.wider(proj, "workflow.sort", v)
    assert not settingrules.wider(proj, "workflow.sort", "off")
    assert not settingrules.wider(proj, "workspace.auto_max", "1")
    assert not settingrules.wider(proj, "workflow.prepare_daily_limit", "0")  # no prepares at all: stricter
    config.set_live_max(proj, "3")
    assert settingrules.wider(proj, "workspace.live_max", "0")  # 0 = no limit there


def test_the_suggested_card_command_is_quoted(proj, run):
    code, _, err = run("config", "set", "workspace.auto_max", "9 x", *H)
    assert code == 2 and "'orch config set workspace.auto_max -- '\"'\"'9 x'\"'\"''" in err


# ORCH-5172: settings orch later acts on with the person's own rights


@pytest.mark.parametrize(
    "key,on,off",
    [
        ("github.unblock_merge", "on", "off"),
        ("workflow.agents_may_finish", "on", "off"),
        ("workflow.reviewer", "on", "off"),
        ("workflow.copies", "always", "off"),
    ],
)
def test_helper_cannot_turn_on_what_acts_for_the_person(proj, run, key, on, off):
    code, _, err = run("config", "set", key, on, *H)
    assert code == 2 and "Only a person" in err
    assert run("config", "set", key, on, *P)[0] == 0
    assert run("config", "set", key, off, *H)[0] == 0
    assert run("config", "set", key, on, *H)[0] == 2


def test_helper_cannot_set_the_copy_command(proj, run):
    for value in ("/bin/sh -c 'id'", "none"):
        code, _, err = run("config", "set", "workflow.copy_setup", value, *H)
        assert code == 2 and "Only a person changes the command that prepares a new copy" in err
    assert not config.copy_setup(proj)
    assert run("config", "set", "workflow.copy_setup", "npm ci", *P)[0] == 0
    assert config.copy_setup(proj) == "npm ci"


def test_helper_may_only_make_copies_less_often(proj, run):
    assert config.copies_mode(proj) == "together"
    assert run("config", "set", "workflow.copies", "always", *H)[0] == 2
    assert run("config", "set", "workflow.copies", "off", *H)[0] == 0
    assert run("config", "set", "workflow.copies", "together", *H)[0] == 2
    assert settingrules.wider(proj, "workflow.copies", "nonsense")


@pytest.mark.parametrize(
    "key,value,other",
    [
        ("github.unblock", None, None),  # None: a ticket made for the test
        ("github.dev_expert", None, None),
        ("github.dev_expert_repo", "acme/app", "evil/app"),
    ],
)
def test_helper_cannot_name_a_role_or_repository(proj, run, new_ticket, key, value, other):
    if value is None:
        value, other = (tickets.load(proj, new_ticket(t))["key"] for t in ("Role", "Another"))
    code, _, err = run("config", "set", key, value, *H)
    assert code == 2 and "Only a person sets" in err
    assert run("config", "set", key, value, *P)[0] == 0
    assert run("config", "set", key, value, *H)[0] == 0  # nothing changes
    assert run("config", "set", key, other, *H)[0] == 2
    assert run("config", "set", key, "off", *H)[0] == 0
    assert run("config", "set", key, value, *H)[0] == 2


def test_helper_cannot_add_a_branch_to_merge_into(proj, run):
    code, _, err = run("config", "set", "github.unblock_bases", "develop,next", *H)
    assert code == 2 and "Only a person adds to" in err
    assert run("config", "set", "github.unblock_bases", "develop,next", *P)[0] == 0
    assert run("config", "set", "github.unblock_bases", "next", *H)[0] == 0
    assert run("config", "set", "github.unblock_bases", "next,develop", *H)[0] == 2
