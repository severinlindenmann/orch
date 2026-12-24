"""ORCH-4724: the rules of this workspace (.orch/workspace-rules.md) and the weekly list of old facts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest
from testclock import DAY, Clock, at

from orch import harness, skills, workcheck, workrules
from orch.errors import Refused

TODAY = DAY
H = ("--by", "agent:claude")


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """The rules file on the shared test clock: midnight during a run changes nothing."""
    return Clock(at(12)).patch(monkeypatch, workrules)


def stamp(p, age: int = 0) -> None:
    """The file was last changed `age` days ago, on the test clock."""
    t = at(12, day=TODAY - timedelta(days=age)).timestamp()
    os.utime(p, (t, t))
    shift = p.stat().st_mtime - t  # CI's fake clock (libfaketime) shows every file time moved by its offset
    os.utime(p, (t - shift, t - shift))


def day(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def put(proj, text: str, age: int = 0) -> None:
    p = workrules.path(proj)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    stamp(p, age)


def agents_text(proj) -> str:
    return (harness.harness_dir(proj) / "AGENTS.orch.md").read_text(encoding="utf-8")


def test_a_helper_adds_a_line_and_every_helper_reads_it_first(proj, run):
    run("init")
    assert "Rules of this workspace" not in agents_text(proj) and not workrules.path(proj).exists()
    code, out, err = run("rules", "add", "services", "Calendar: use the Microsoft connection", *H)
    assert code == 0 and "Added" in out and "Next:" in out, err
    assert run("rules", "add", "style", "Mails: short, in German", *H)[0] == 0
    text = agents_text(proj)
    assert text.startswith("## Rules of this workspace\n")
    assert "win over orch's general rules" in text and "AGENTS.md wins over these" in text
    assert "never change when to ask a person" in text
    if sys.platform != "win32":
        assert workrules.path(proj).stat().st_mode & 0o077 == 0  # names of people: only this account reads it
    assert f"### Services\n- Calendar: use the Microsoft connection ({day(0)})\n### Style\n" in text
    assert text.index("Mails: short") < text.index("## orch workspace")


def test_the_same_line_twice_is_kept_once_and_checked_today(proj):
    put(proj, f"## Style\n- Mails: short ({day(40)})\n")
    assert workrules.add(proj, "style", "mails:  SHORT") is False
    assert workrules.read(proj) == [{"section": "Style", "text": "Mails: short", "checked": day(0)}]


def test_the_persons_own_text_stays(proj):
    own = "# Ours\n\nA word first.\n\n## People\n\n- Anna: prices\n\nA note.\n\n"
    own += "## Other\n\n```\n- not a rule\n```\n"
    put(proj, own)
    workrules.add(proj, "people", "Ben: invoices")
    workrules.add(proj, "services", "Bank: read only")
    got = workrules.path(proj).read_text(encoding="utf-8")
    want = own.replace("- Anna: prices\n", f"- Anna: prices ({day(0)})\n- Ben: invoices ({day(0)})\n")
    assert got == want + f"\n## Services\n\n- Bank: read only ({day(0)})\n"
    assert [r["text"] for r in workrules.read(proj)] == ["Anna: prices", "Ben: invoices", "Bank: read only"]


def test_windows_line_ends_and_an_empty_heading(proj):
    workrules.path(proj).parent.mkdir(parents=True, exist_ok=True)
    workrules.path(proj).write_bytes(
        b"\xef\xbb\xbf## Services\r\n\r\n## Style\r\n\r\n- Gr\xc3\xbcezi (2026-02-31)\r\n"
    )
    stamp(workrules.path(proj))
    workrules.add(proj, "services", "Bank: read only")
    rows = workrules.read(proj)
    assert [(r["section"], r["text"], r["checked"]) for r in rows] == [
        ("Services", "Bank: read only", day(0)),
        ("Style", "Grüezi (2026-02-31)", day(0)),  # no real day: part of the words
    ]


def test_keep_change_remove_by_words(proj, run):
    put(
        proj,
        f"## People\n- Anna: prices ({day(50)})\n"
        f"- Anna: prices and stock ({day(50)})\n- Ben: IT ({day(50)})\n",
    )
    assert run("rules", "keep", "anna: prices", *H)[0] == 0  # the whole line beats a part of another
    assert [r["checked"] for r in workrules.read(proj)] == [day(0), day(50), day(50)]
    code, _, err = run("rules", "remove", "anna", *H)
    assert code == 2 and "2 lines" in err and "orch rules show" in err
    assert run("rules", "change", "ben", "Cleo: IT", *H)[0] == 0
    assert run("rules", "remove", "stock", *H)[0] == 0
    assert [r["text"] for r in workrules.read(proj)] == ["Anna: prices", "Cleo: IT"]
    code, _, err = run("rules", "keep", "nobody", *H)
    assert code == 2 and "orch rules show" in err


def test_show_and_old_as_text_and_json(proj, run):
    assert "No rules of this workspace yet" in run("rules", "show")[1]
    put(proj, f"## Services\n- Bank: read only ({day(28)})\n- Mail: Microsoft ({day(27)})\n")
    out = run("rules", "show")[1]
    assert "Services\n" in out and f"Mail: Microsoft  (checked {day(27)})" in out
    assert [r["text"] for r in json.loads(run("rules", "old", "--json")[1])["lines"]] == ["Bank: read only"]
    assert len(json.loads(run("rules", "show", "--json")[1])["lines"]) == 2


def test_a_line_without_a_day_counts_from_the_files_last_change(proj):
    put(proj, "- Mail: Microsoft\n")
    assert workrules.old(proj) == []
    put(proj, f"- Mail: Microsoft\n- Bank ({day(3)})\n", age=30)
    assert [r["text"] for r in workrules.old(proj)] == ["Mail: Microsoft"]


def test_a_hand_written_line_keeps_its_age_when_another_line_is_saved(proj):
    put(proj, "## Style\n- Mail: Microsoft\n", age=40)
    workrules.add(proj, "style", "Short")
    assert [(r["text"], r["checked"]) for r in workrules.old(proj)] == [("Mail: Microsoft", day(40))]


def test_a_day_to_come_belongs_to_the_words(proj):
    ahead = (TODAY + timedelta(days=400)).isoformat()
    workrules.add(proj, "services", f"Contract ends ({ahead})")
    workrules.add(proj, "services", f"Started ({day(400)})")
    assert [r["text"] for r in workrules.read(proj)] == [f"Contract ends ({ahead})", f"Started ({day(400)})"]
    assert {r["checked"] for r in workrules.read(proj)} == {day(0)}
    put(proj, f"- Contract ends ({ahead})\n")
    assert workrules.read(proj)[0]["checked"] is None


def test_an_open_code_fence_hides_no_line(proj):
    put(proj, "## Style\n```\n- Short\n")
    workrules.add(proj, "people", "Anna: prices")
    assert [r["text"] for r in workrules.read(proj)] == ["Short", "Anna: prices"]


def test_a_top_heading_of_the_person_stays_in_the_text(proj):
    put(proj, "# Style\n- Short\n")
    assert "### Style\n- Short" in workrules.text(proj)


def test_work_check_lists_old_facts_once_a_week_and_asks_nobody(proj, run):
    put(proj, f"## Services\n- Claude is not signed in yet ({day(35)})\n- Bank: read only ({day(1)})\n")
    code, out, _ = run("work-check")
    assert code == 0 and "- Services: Claude is not signed in yet" in out and "Bank" not in out
    assert "without asking the person" in out and "Leave a line you cannot check" in out
    assert "nobody checked" not in run("work-check")[1]  # once this week
    later = TODAY + timedelta(days=7)
    assert "not signed in" in workrules.weekly(proj, later)
    marks = [p.name for p in (proj / ".orch" / "run").glob("workspace-rules-*")]
    assert len(marks) == 1  # last week's marker is gone


def test_work_check_is_silent_without_old_facts_and_keeps_its_json(proj, run):
    assert run("work-check")[1] == ""
    put(proj, f"- Bank ({day(1)})\n")
    assert workrules.weekly(proj) == ""
    put(proj, f"- Bank ({day(90)})\n")
    assert set(json.loads(run("work-check", "--json")[1])) == {"remind", "files", "line"}
    assert "Bank" in workrules.weekly(proj)  # --json did not use up this week's list


def test_a_long_file_is_cut_at_a_whole_line_with_a_note(proj):
    put(proj, "## Style\n" + "".join(f"- rule {i:03d} " + "ä" * 40 + "\n" for i in range(60)))
    text = workrules.text(proj)
    assert text.endswith(workrules.CUT + "\n")
    assert len(text.encode()) < workrules.CAP + len(workrules.HEAD) + len(workrules.CUT) + 10
    assert all(ln.endswith("ä" * 40) for ln in text.split("\n") if ln.startswith("- "))


def test_a_file_that_cannot_be_read_never_stops_a_start(proj, run, monkeypatch):
    run("init")
    workrules.path(proj).write_bytes(b"- caf\xe9\n")
    assert workrules.text(proj) == "" and workrules.weekly(proj) == ""
    workrules.refresh(proj)
    with monkeypatch.context() as m:
        m.setattr(workrules, "text", lambda root: 1 / 0)
        workrules.refresh(proj)  # whatever goes wrong
    assert "orch workspace" in agents_text(proj)
    code, _, err = run("rules", "add", "style", "Short", *H)
    assert code == 2 and "UTF-8" in err
    assert workrules.path(proj).read_bytes() == b"- caf\xe9\n"


@pytest.mark.skipif(sys.platform == "win32", reason="links need rights on Windows")
def test_a_link_is_refused_and_its_target_stays(proj, tmp_path):
    target = tmp_path / "outside.md"
    target.write_text("- x\n", encoding="utf-8")
    (proj / ".orch").mkdir(exist_ok=True)
    workrules.path(proj).symlink_to(target)
    with pytest.raises(Refused):
        workrules.add(proj, "style", "Short")
    assert target.read_text(encoding="utf-8") == "- x\n" and workrules.text(proj) == ""


def test_a_hand_edit_reaches_the_next_helper_and_its_own_copy(proj, run, tmp_path):
    run("init")
    put(proj, "## Style\n- Mails in German\n")
    assert "Mails in German" not in agents_text(proj)
    copy = tmp_path / "copy"
    copy.mkdir()
    skills.apply_copy_files(proj, copy)
    assert "Mails in German" in agents_text(proj)
    own = copy / harness.COPY_HARNESS / "AGENTS.orch.md"
    if own.exists():  # only for a tool that reads a local instruction file
        assert "Mails in German" in own.read_text(encoding="utf-8")
    workrules.path(proj).unlink()
    workrules.refresh(proj)
    assert "Rules of this workspace" not in agents_text(proj)


def test_the_file_stays_out_of_git(proj, run):
    if subprocess.run(["git", "init", "-q", str(proj)], check=False).returncode:
        pytest.skip("no git")
    run("init")
    ignore = proj / ".orch" / ".gitignore"  # as an older orch left it
    ignore.write_text(
        ignore.read_text(encoding="utf-8").replace("workspace-rules.md\n", ""), encoding="utf-8"
    )
    run("rules", "add", "people", "Anna decides about prices", *H)
    assert "workspace-rules.md" in ignore.read_text(encoding="utf-8")
    warn = harness.git_visible_warning(proj)
    assert not warn or "workspace-rules" not in warn


def test_the_hook_form_of_work_check_says_nothing_of_old_facts(proj, capsys, monkeypatch):
    put(proj, f"- Bank ({day(90)})\n")
    monkeypatch.setattr("sys.stdin", open(os.devnull, encoding="utf-8"))
    assert workcheck.hook_main(["work-check", "--hook", "claude"]) == 0
    assert "Bank" not in capsys.readouterr().out
