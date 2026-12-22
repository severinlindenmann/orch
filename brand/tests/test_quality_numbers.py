"""scripts/quality_numbers.py counts what the write-up "orch builds orch" says it counts (ORCH-4636)."""

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("quality_numbers", ROOT / "scripts" / "quality_numbers.py")
q = importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)

DAYS = ("2026-11-24", "2026-12-21")
WAITS = "Sent back by the Reviewer: The Reviewer found work missing: pull request #12 is not merged yet."
END = " Finish it and send the ticket to Review again."


def _ticket(tid, *lines, status="done", at="2026-12-01T10:00:00Z"):
    return {"id": tid, "created_at": at, "status": status, "history": [{"at": at, "text": x} for x in lines]}


def test_a_send_back_for_missing_proof_is_not_mixed_with_an_unmerged_pull_request():
    both = WAITS.replace("missing: ", "missing: the check on 'Test it' failed; ") + END
    n = q.ticket_numbers(
        [
            _ticket("t_a", "agent:claude finished the work and sent it to Review", WAITS + END),
            _ticket("t_b", "Status open -> review", both),
            _ticket("t_c", "Ready for your review: x"),
            _ticket("t_d", WAITS + END, at="2026-11-23T23:59:59Z"),  # the day before
            _ticket("t_e", "Status review -> done"),
        ],
        *DAYS,
    )
    assert (n["created"], n["sent_to_review"], n["sent_back_tickets"]) == (4, 3, 2)
    assert (n["sent_back_only_unmerged_pr"], n["sent_back_proof_or_work_missing"]) == (1, 1)


def _pr(number, title="x", head="copilot/x", merged=None):
    return {
        "number": number, "title": title, "head": head, "base": "develop", "by": "a",
        "created_at": "2026-12-01T10:00:00Z", "merged_at": merged,
    }  # fmt: skip


def test_red_and_split_groups():
    day = "2026-12-02T10:00:00Z"
    prs = [
        _pr(1, merged=day),
        _pr(2),
        _pr(10, "Merge queue: #1, #2", "orch-queue/a"),
        _pr(11, "Merge queue: #1", "orch-queue/b", day),
        _pr(12, "Merge queue: #2", "orch-queue/c"),
        _pr(13, "Merge queue: #1", "orch-queue/d"),  # closed without a red check: not red
        _pr(14, "Full-suite check of a batch", "orch-queue/e"),  # not a group
    ]
    checks = {
        10: {"gate": "FAILURE", "x": "SUCCESS"},
        11: {"gate": "SUCCESS", "quarantine": "FAILURE"},
        12: {"tests": "TIMED_OUT"},
        13: {"tests": "CANCELLED"},
    }
    n = q.queue_numbers(prs, checks, *DAYS)
    assert (n["groups"], n["merged"], n["merged_but_red"], n["red"]) == (4, 1, 0, 2)
    assert (n["red_with_several"], n["red_and_split"], n["closed_or_open_not_red"]) == (1, 1, 1)
    assert (n["red_alone_prs"], n["red_alone_prs_merged_later"]) == (1, 0)
    done = q.pr_numbers([*prs, _pr(3, merged=day)], *DAYS)  # a group is not a change of its own
    assert (done["merged_into_develop"], done["merged_through_a_group"]) == (2, 1)


def _answer(mid, out, at="2026-12-01T10:00:00Z"):
    usage = {
        "input_tokens": 1_000_000, "output_tokens": out, "cache_read_input_tokens": 1_000_000,
        "cache_creation_input_tokens": 2_000_000, "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000},
    }  # fmt: skip
    return json.dumps(
        {"type": "assistant", "timestamp": at, "message": {"id": mid, "model": "opus", "usage": usage}}
    )


def test_an_answer_counts_once_even_on_several_lines_and_in_two_files(tmp_path):
    lines = [
        _answer("m1", 5),
        _answer("m1", 1_000_000),
        _answer("m2", 9, at="2026-11-23T10:00:00Z"),
        "{broken",
    ]
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(lines), "utf-8")
    rows = q.read_conversation((str(f), *DAYS)) * 2
    # input 4 + write 4 x 1.25 + write 1 h 4 x 2 + read 0.2 + output 20
    assert q.cost_numbers(rows, lambda m: (4.0, 20.0, 0.2))["list_price_usd"] == 37


def test_reverts_count_by_their_day_in_utc(tmp_path):
    def git(*args, at=None):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        if at:
            env |= {"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at}
        who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "-C", str(tmp_path), *who, *args], check=True, capture_output=True, env=env)

    git("init", "-q", "-b", "develop")
    for words, at in (
        ("Reverts are rare", "2026-12-01T10:00:00+00:00"),  # not a revert
        ('Revert "x"', "2026-12-01T10:00:00+00:00"),
        ('Revert "late"', "2026-12-22T00:30:00+01:00"),  # 21 Dec in UTC
        ('Revert "after"', "2026-12-21T23:30:00-02:00"),  # 22 Dec in UTC
    ):
        git("commit", "-q", "--allow-empty", "-m", words, at=at)
    found = q.revert_commits(str(tmp_path), *DAYS, ref="develop")
    assert [row.split(" ", 2)[2] for row in found] == ['Revert "late"', 'Revert "x"']
    assert found[0].startswith("2026-12-21 ")


def test_a_broken_ticket_file_stops_the_count(tmp_path, monkeypatch):
    monkeypatch.setattr(q.time, "sleep", lambda s: None)
    f = tmp_path / "t_a.json"
    f.write_text("{", "utf-8")
    with pytest.raises(SystemExit, match="t_a.json"):
        q.read_ticket(f)
