"""ORCH-4150: one who-may-change table for `orch config set` and the Settings page.

A helper may only make a `stricter` setting stricter, never changes a `person` setting, and changes a
`helper` setting freely; a person is never refused by the table."""

from __future__ import annotations

import pytest

from orch import config, settingrules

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
    ],
)
def test_helper_may_only_lower_a_number(proj, run, key, wide, narrow):
    code, _, err = run("config", "set", key, wide, *H)
    assert code == 2 and "Only" in err and "raise" in err
    assert run("config", "set", key, narrow, *H)[0] == 0
    assert run("config", "set", key, wide, *P)[0] == 0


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
    """ORCH-5017: Settings > Limits sets it, so the table lists it with its value; the command keeps its own refusal."""
    row = next(r for r in settingrules.table(proj) if r["key"] == "workflow.budget_cap_percent")
    assert row["rule"] == settingrules.STRICTER and row["value"] == 100
    assert run("config", "set", "workflow.budget_cap_percent", "80", *H)[0] == 0
    assert run("config", "set", "workflow.budget_cap_percent", "90", *H)[0] == 2
    assert config.budget_cap_percent(proj) == 80
    assert run("config", "set", "workflow.budget_cap_percent", "90", *P)[0] == 0
    assert next(r for r in settingrules.table(proj) if r["key"] == "workflow.budget_cap_percent")["value"] == 90


def test_helper_setting_is_open(proj, run):
    assert run("config", "set", "workflow.decision_first", "on", *H)[0] == 0
    assert config.decision_first_on(proj)


def test_an_agent_in_the_environment_cannot_pass_as_a_person(proj, run, monkeypatch):
    from orch import tickets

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
