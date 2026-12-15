"""ORCH-3553: the 200-character ticket summary limit is named wherever orch shows the summary command, and
`orch ticket status <id> done --summary "<line>"` writes the summary and finishes in one command."""

import json
from pathlib import Path

from orch import runs

SKILL = Path(__file__).resolve().parents[1] / "skills" / "orch"


def read(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


def test_brief_names_the_limit_and_the_one_command_finish(tmp_path):
    ticket = {"id": "t_lim0001", "title": "Limit", "note": "n", "checklist": []}
    prompt = runs.fresh_prompt(ticket, [], tmp_path)
    assert "orch ticket summary t_lim0001" in prompt and "at most 200 characters" in prompt
    assert 'orch ticket status t_lim0001 done --summary "' in prompt


def test_agents_block_and_skill_name_the_limit():
    block = " ".join((SKILL / "AGENTS-block.md").read_text(encoding="utf-8").split())
    step5 = block[block.index("5. ") :]
    assert "at most 200 characters" in step5 and "done --summary" in step5
    skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "Steps and details go in the ticket summary" not in skill  # details never go in the summary
    lines = [x for x in skill.splitlines() if "orch ticket summary <id>" in x and x.startswith("    ")]
    assert lines and all("at most 200 characters" in x for x in lines)
    assert "orch ticket status <id> done --summary" in skill


def test_status_done_with_summary_writes_it_and_finishes(proj, run, new_ticket):
    tid = new_ticket()
    code, _, err = run("ticket", "status", tid, "done", "--by", "agent:claude")
    assert code == 2 and "--summary" in err and "200 characters" in err
    code, _, err = run(
        "ticket", "status", tid, "done", "--summary", "Fixed it; nothing left.", "--by", "agent:claude"
    )
    assert code == 0, err
    t = read(proj, tid)
    assert t["summary"] == "Fixed it; nothing left." and t["status"] == "review"


def test_status_done_with_a_long_summary_changes_nothing(proj, run, new_ticket):
    tid = new_ticket()
    code, _, err = run("ticket", "status", tid, "done", "--summary", "x" * 201, "--by", "agent:claude")
    assert code == 2 and "at most 200 characters" in err and "step note" in err
    t = read(proj, tid)
    assert not t.get("summary") and t["status"] == "open"
