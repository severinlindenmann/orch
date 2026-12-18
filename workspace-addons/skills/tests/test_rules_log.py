"""ORCH-4334: the Skills add-on writes its changes to the one rules log and answers `rules now` / `rules past`."""

import json

from orch_skills import cli


def test_a_turn_off_is_one_row_in_the_rules_log(ws, capsys):
    from orch import rulelog

    assert cli.main(["--dir", str(ws), "off", "skill:orch:orch-hello", "--by", "human:Anna", "--json"]) == 0
    rows = rulelog.read(ws, area="skills")
    assert len(rows) == 1
    r = rows[0]
    assert r["by"] == "human:Anna" and r["kind"] == "change"
    assert r["what"] == "Skill \u201corch-hello\u201d turned off"
    # the add-on's own history is kept too (dual write)
    assert (ws / ".orch/addons/skills/history.jsonl").exists()


def test_now_prints_one_json_line(ws, capsys):
    assert cli.main(["--dir", str(ws), "rules", "now"]) == 0
    line = json.loads(capsys.readouterr().out)["line"]
    assert "skills and logins" in line


def test_past_prints_the_older_history_as_rows(ws, capsys):
    cli.main(["--dir", str(ws), "off", "skill:orch:orch-hello", "--by", "human:Anna", "--json"])
    cli.main(["--dir", str(ws), "on", "skill:orch:orch-hello", "--by", "human:Anna", "--json"])
    capsys.readouterr()
    assert cli.main(["--dir", str(ws), "rules", "past"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["what"].split("\u201d")[-1].strip() for r in rows] == ["turned off", "turned on"]
    assert all(r["at"].endswith("Z") and r["by"] == "human:Anna" for r in rows)
