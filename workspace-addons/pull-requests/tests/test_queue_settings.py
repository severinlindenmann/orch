"""`orch pull-requests queue set` and the Merge queue card's two acts (ORCH-5019): one path for the terminal and
the add-on's Settings page, a person's choice, never a value the queue would quietly ignore."""

import json

import pytest

from orch_pull_requests import cli, settings


def run(root, capsys, monkeypatch, *argv):
    monkeypatch.chdir(root)
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_without_a_value_it_only_says_how_it_is_set(ws, capsys, monkeypatch):
    code, out, _ = run(ws, capsys, monkeypatch, "queue", "set")
    assert code == 0
    assert out.splitlines()[0] == (
        "Merge queue: up to 5 pull requests in one group; each group is checked on GitHub."
    )
    assert "orch pull-requests queue set --max-group" in out  # the next step
    assert not (ws / ".orch" / "config.toml").exists()  # a look writes nothing


def test_a_person_sets_both_and_the_queue_reads_them(ws, capsys, monkeypatch):
    (ws / ".orch" / "config.toml").write_text('[pull_requests]\nlogin = "anna"\n', encoding="utf-8")
    code, out, _ = run(
        ws, capsys, monkeypatch, "queue", "set", "--max-group", "8", "--group-check", "local", "--json"
    )
    got = json.loads(out)
    assert code == 0 and got["changed"] is True
    assert (got["max_group"], got["group_check"], got["bases"]) == (8, "local", ["develop"])
    assert settings.max_group(ws) == 8 and settings.group_check(ws) == "local"
    assert settings.login(ws) == "anna"  # the rest of the file stays
    code, out, _ = run(ws, capsys, monkeypatch, "queue", "set", "--max-group", "8")
    assert code == 0 and "Already like that. Nothing changed." in out


@pytest.mark.parametrize(
    "argv",
    [("--max-group", "0"), ("--max-group", "21"), ("--group-check", "cloud")],
)
def test_a_value_outside_the_choices_is_refused_and_not_written(ws, capsys, monkeypatch, argv):
    code, out, err = run(ws, capsys, monkeypatch, "queue", "set", *argv, "--json")
    assert code == 2 and "error" in json.loads(out) and err.strip()
    assert not (ws / ".orch" / "config.toml").exists()


@pytest.mark.parametrize("env", [{"ORCH_RUN": "r_1"}, {"ORCH_AGENT": "claude"}, {"CLAUDECODE": "1"}])
def test_a_helper_is_refused_whatever_by_says(ws, capsys, monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    code, _, err = run(ws, capsys, monkeypatch, "queue", "set", "--max-group", "3", "--by", "human:anna")
    assert code == 2 and "Only a person changes the merge queue's settings" in err
    assert settings.max_group(ws) == 5
    code, _, err = run(ws, capsys, monkeypatch, "act", "group-size", "--by", "human:anna", "--", "3")
    assert code == 2 and settings.max_group(ws) == 5
    assert run(ws, capsys, monkeypatch, "queue", "set")[0] == 0  # reading stays open to a helper


def test_by_an_agent_is_refused(ws, capsys, monkeypatch):
    code, _, err = run(ws, capsys, monkeypatch, "queue", "set", "--group-check", "local", "--by", "agent:x")
    assert code == 2 and "Only a person" in err and settings.group_check(ws) == "github"


def test_the_cards_clicks_run_the_same_command(ws, capsys, monkeypatch):
    # the dashboard sends: orch pull-requests act <verb> --by human:<who> --json -- <value>
    code, out, _ = run(ws, capsys, monkeypatch, "act", "group-size", "--by", "human:anna", "--json", "--", "12")
    assert code == 0 and json.loads(out)["max_group"] == 12 and settings.max_group(ws) == 12
    code, out, _ = run(
        ws, capsys, monkeypatch, "act", "group-check", "--by", "human:anna", "--json", "--", "shadow"
    )
    assert code == 0 and json.loads(out)["group_check"] == "shadow" and settings.group_check(ws) == "shadow"
    for verb, bad in (("group-size", "2x"), ("group-size", "99"), ("group-check", "none")):
        code, out, _ = run(ws, capsys, monkeypatch, "act", verb, "--by", "human:anna", "--json", "--", bad)
        assert code == 2 and "error" in json.loads(out)
    assert (settings.max_group(ws), settings.group_check(ws)) == (12, "shadow")


def test_both_acts_are_for_people_in_the_manifest():
    import tomllib
    from pathlib import Path

    m = tomllib.loads(
        (Path(cli.__file__).parent / "orch-addon.toml").read_text(encoding="utf-8")
    )
    assert {m["acts"][v]["who"] for v in ("group-size", "group-check")} == {"people"}
