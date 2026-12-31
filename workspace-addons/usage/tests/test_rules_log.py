"""ORCH-4334: Usage writes its changes to the one rules log and answers `rules now` / `rules past`."""

import json

from conftest import jrun


def test_a_limit_change_is_one_row_in_the_rules_log(cli, fake_switcher, ws):
    from orch import rulelog

    jrun(cli, "list")
    code, _ = jrun(cli, "limit", "second", "70", "--period", "week", "--by", "human:Anna")
    assert code == 0
    rows = [r for r in rulelog.read(ws, area="spending") if r["by"] == "human:Anna"]
    assert len(rows) == 1
    r = rows[0]
    assert r["kind"] == "change"
    assert "70%" in r["what"] and r["after"]


def test_what_usage_does_by_itself_is_a_did_line_by_orch(ws):
    from orch import rulelog

    from orch_usage import rulelines, store

    rulelines.record_rows(
        ws,
        [{"at": store.now(), "who": "usage", "what": "switched to Main", "label": "Usage", "after": "Main"}],
    )
    assert rulelog.read(ws, area="spending") == []  # not a person's change
    rows = rulelog.read(ws, area="spending", did=True)
    assert rows[0]["kind"] == "did" and rows[0]["by"] == "orch:spending"


def test_a_seen_warning_is_not_a_rule_change(ws):
    from orch import rulelog

    from orch_usage import rulelines

    rulelines.record_rows(ws, [{"who": "human:Anna", "what": "warning seen: x", "label": "Usage"}])
    assert rulelog.read(ws, area="spending", did=True) == []


def test_now_and_past_print_valid_json(cli, fake_switcher, ws):
    jrun(cli, "list")
    jrun(cli, "limit", "second", "70", "--period", "week", "--by", "human:Anna")
    code, out, _ = cli("rules", "now")
    assert code == 0 and "limit" in json.loads(out)["line"]
    code, out, _ = cli("rules", "past")
    rows = json.loads(out)
    assert code == 0 and rows and all(r["at"].endswith("Z") and r["what"] and r["by"] for r in rows)
    assert any(r["by"] == "human:Anna" and r["kind"] == "change" for r in rows)


def test_how_helpers_start_is_a_rule_change_with_its_person(cli, ws, monkeypatch):
    """only-keys and gateway-policy are a person's rules for helper starts: each real change is one line."""
    from orch import rulelog

    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)  # a person in a terminal, not a helper
    anna = ("--by", "human:Anna")
    for args in (
        ("only-keys", "on"),
        ("only-keys", "on"),
        ("gateway-policy", "direct"),
        ("gateway-policy", "off"),
    ):
        assert cli(*args, *anna)[0] == 0
    assert cli("gateway-policy")[0] == 0  # only reading it writes nothing
    rows = rulelog.read(ws, area="spending")
    assert {r["by"] for r in rows} == {"human:Anna"} and {r["kind"] for r in rows} == {"change"}
    assert [(r["before"], r["after"]) for r in reversed(rows)] == [
        ("off", "on"),
        ("off", "direct"),
        ("direct", "off"),
    ]
