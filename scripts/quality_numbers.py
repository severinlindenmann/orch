#!/usr/bin/env python3
"""The numbers in the write-up "orch builds orch" (ORCH-4636), from tickets, GitHub and conversations.

Reads only; it never changes a ticket or anything on GitHub. No AI call.

  python3 scripts/quality_numbers.py --workspace ~/workspace-orch --since 2026-11-24 --until 2026-12-21

Both days count in full (UTC). Leave out --transcripts to skip the cost.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

SENT_BACK = "Sent back by the Reviewer: "
NOT_MERGED = re.compile(r"pull request #\d+ is not merged yet")
LEAD = re.compile(r"^The Reviewer (?:found work missing|has a question): ")
TO_REVIEW = re.compile(r"^Ready for your review|-> review$|finished the work and sent it to (?:Review|Check)")
TAIL = re.compile(r"\s*Finish it and send the ticket to (?:Review|Check) again\.?\s*$")
QUEUE_BRANCH = "orch-queue/"
RED = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE"}
WHOLE = "gate"  # the one check that sums up the required ones; groups before it existed have none


def inside(at: str | None, since: str, until: str) -> bool:
    return bool(at) and since <= str(at)[:10] <= until


# --- tickets --------------------------------------------------------------------------------------


def read_ticket(path: Path) -> dict:
    """One ticket file; read again when a helper is writing it right now. Never left out silently."""
    for wait in (0.5, 1, 2, 0):
        try:
            return json.loads(path.read_text("utf-8"))
        except ValueError:
            time.sleep(wait)
    raise SystemExit(f"{path.name} is not readable JSON: repair it, then run this again.")


def only_unmerged(text: str) -> bool:
    """Sent back for nothing but a pull request that had not merged yet."""
    body = TAIL.sub("", LEAD.sub("", text[len(SENT_BACK) :]))
    return bool(NOT_MERGED.search(body)) and not NOT_MERGED.sub("", body).strip(" ;.")


def ticket_numbers(tickets: list[dict], since: str, until: str) -> dict:
    reviewed, back, unmerged, missing = set(), set(), set(), set()
    events = 0
    for t in tickets:
        for e in t.get("history") or []:
            text = str(e.get("text") or "")
            if not inside(e.get("at"), since, until):
                continue
            if TO_REVIEW.search(text):
                reviewed.add(t["id"])
            if text.startswith(SENT_BACK):
                events += 1
                back.add(t["id"])
                (unmerged if only_unmerged(text) else missing).add(t["id"])
    now = {t["id"]: t.get("status") for t in tickets}
    return {
        "created": sum(inside(t.get("created_at"), since, until) for t in tickets),
        "sent_to_review": len(reviewed | back),
        "sent_back_times": events,
        "sent_back_tickets": len(back),
        "sent_back_only_unmerged_pr": len(unmerged - missing),
        "sent_back_proof_or_work_missing": len(missing),
        "sent_back_status_now": dict(Counter(now[i] for i in back)),
    }


# --- merge queue ----------------------------------------------------------------------------------


def members(title: str) -> frozenset[int]:
    if not title.startswith("Merge queue:"):
        return frozenset()
    return frozenset(int(n) for n in re.findall(r"#(\d+)", title))


def is_red(checks: dict[str, str]) -> bool:
    """Red by the summing check when the group has one, else by any failed check."""
    if checks.get(WHOLE):
        return checks[WHOLE] in RED
    return any(c in RED for c in checks.values())


def queue_numbers(prs: list[dict], checks: dict[int, dict[str, str]], since: str, until: str) -> dict:
    groups = sorted(
        (p for p in prs if p["head"].startswith(QUEUE_BRANCH) and members(p["title"])),
        key=lambda p: p["number"],
    )
    merged_prs = {p["number"] for p in prs if p["merged_at"]}
    mine = [g for g in groups if inside(g["created_at"], since, until)]
    red = [g for g in mine if not g["merged_at"] and is_red(checks.get(g["number"], {}))]
    several = [g for g in red if len(members(g["title"])) > 1]
    split = [
        g
        for g in several
        if any(o["number"] > g["number"] and members(o["title"]) < members(g["title"]) for o in groups)
    ]
    alone = {n for g in red if len(members(g["title"])) == 1 for n in members(g["title"])}
    return {
        "groups": len(mine),
        "merged": sum(bool(g["merged_at"]) for g in mine),
        "merged_but_red": sum(bool(g["merged_at"]) and is_red(checks.get(g["number"], {})) for g in mine),
        "red": len(red),
        "red_with_several": len(several),
        "red_and_split": len(split),
        "closed_or_open_not_red": sum(not g["merged_at"] for g in mine) - len(red),
        "red_alone_prs": len(alone),
        "red_alone_prs_merged_later": len(alone & merged_prs),
    }


def pr_numbers(prs: list[dict], since: str, until: str) -> dict:
    done = [
        p
        for p in prs
        if p["base"] == "develop"
        and inside(p["merged_at"], since, until)
        and not p["head"].startswith(QUEUE_BRANCH)
    ]
    groups = [p for p in prs if p["head"].startswith(QUEUE_BRANCH) and p["merged_at"]]
    grouped = {n for g in groups for n in members(g["title"])}
    return {
        "merged_into_develop": len(done),
        "merged_through_a_group": sum(p["number"] in grouped for p in done),
        "by_login": dict(Counter(p["by"] for p in done)),
    }


def _gh(*args: str) -> object:
    for wait in (1, 2, 4, 0):
        r = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
        if r.returncode == 0:
            return json.loads(r.stdout)
        time.sleep(wait)
    raise SystemExit(
        f"GitHub did not answer: {r.stderr.strip()[:200]}. Check `gh auth status` and try again."
    )


def fetch_prs(repo: str) -> list[dict]:
    pick = "[.[]|{number,title,created_at,merged_at,base:.base.ref,head:.head.ref,by:.user.login}]"
    path = f"repos/{repo}/pulls?state=all&per_page=100&sort=created&direction=asc&page="
    newest = _gh(
        f"repos/{repo}/pulls?state=all&per_page=1&sort=created&direction=desc", "--jq", "[.[].number]"
    )
    pages = range(1, newest[0] // 100 + 2)  # numbers are shared with issues, so this is always enough
    with ThreadPoolExecutor(6) as pool:
        rows = [p for page in pool.map(lambda n: _gh(path + str(n), "--jq", pick), pages) for p in page]
    return list({p["number"]: p for p in rows}.values())


def fetch_checks(repo: str, numbers: list[int]) -> dict[int, dict[str, str]]:
    owner, name = repo.split("/")
    part = (
        "commits(last:1){nodes{commit{statusCheckRollup{contexts(first:100){nodes"
        "{... on CheckRun{name conclusion}}}}}}}"
    )

    def some(nums: list[int]) -> dict[int, dict[str, str]]:
        body = " ".join(f"p{n}:pullRequest(number:{n}){{{part}}}" for n in nums)
        data = _gh("graphql", "-f", f'query={{repository(owner:"{owner}",name:"{name}"){{{body}}}}}')
        out = {}
        for key, pr in data["data"]["repository"].items():
            commits = pr["commits"]["nodes"]
            roll = commits[0]["commit"]["statusCheckRollup"] if commits else None
            runs = roll["contexts"]["nodes"] if roll else []
            out[int(key[1:])] = {c["name"]: c["conclusion"] or "" for c in runs if c.get("name")}
        return out

    chunks = [numbers[i : i + 20] for i in range(0, len(numbers), 20)]
    with ThreadPoolExecutor(6) as pool:
        return {k: v for d in pool.map(some, chunks) for k, v in d.items()}


# --- reverts --------------------------------------------------------------------------------------


def revert_commits(git_dir: str, since: str, until: str, ref: str = "origin/develop") -> list[str]:
    """Commits on develop whose first line starts with Revert (a person or `git revert` wrote it)."""
    out = subprocess.run(  # the day in UTC, as everywhere else here, not in the zone of whoever committed
        ["git", "-C", git_dir, "log", ref, "--date=format-local:%Y-%m-%d", "--format=%cd %h %s"],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "TZ": "UTC"},
    ).stdout
    rows = [line.split(" ", 2) for line in out.splitlines()]
    return [
        f"{at[:10]} {sha} {s}"
        for at, sha, s in rows
        if re.match(r"revert\b", s, re.I) and inside(at, since, until)
    ]


# --- cost -----------------------------------------------------------------------------------------


def read_conversation(job: tuple[str, str, str]) -> list[tuple]:
    """Per answer in the window: (id, model, input, cache write 5 min, write 1 h, cache read, output)."""
    path, since, until = job
    rows: dict[str, tuple] = {}
    with open(path, "rb") as f:
        for raw in f:
            if b'"usage"' not in raw or b'"assistant"' not in raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            m = d.get("message") if d.get("type") == "assistant" else None
            if not isinstance(m, dict) or not m.get("usage") or not inside(d.get("timestamp"), since, until):
                continue
            u = m["usage"]
            made = u.get("cache_creation") or {}
            hour = made.get("ephemeral_1h_input_tokens") or 0
            write = (u.get("cache_creation_input_tokens") or 0) - hour
            key = m.get("id") or d.get("uuid")
            rows[key] = (  # one answer is written on several lines: the last one counts
                key,
                str(m.get("model")),
                u.get("input_tokens") or 0,
                max(write, 0),
                hour,
                u.get("cache_read_input_tokens") or 0,
                u.get("output_tokens") or 0,
            )
    return list(rows.values())


def cost_numbers(rows: list[tuple], price) -> dict:
    """List-price dollars per model; a cache write costs 1.25 (5 min) or 2 (1 hour) times the input price."""
    dollars: Counter = Counter()
    unpriced: Counter = Counter()
    for _id, model, plain, w5, w60, read, out in {r[0]: r for r in rows}.values():
        p = price(model)
        if p is None:
            unpriced[model] += 1
            continue
        dollars[model] += (plain * p[0] + w5 * p[0] * 1.25 + w60 * p[0] * 2 + read * p[2] + out * p[1]) / 1e6
    return {
        "list_price_usd": round(sum(dollars.values())),
        "by_model": {k: round(v) for k, v in dollars.most_common()},
        "answers_without_a_price": dict(unpriced),
    }


def conversations(folder: Path, skip: str, since: str) -> list[Path]:
    """Every conversation file not in a skipped folder and changed on or after the first day."""
    start = time.mktime(time.strptime(since, "%Y-%m-%d")) - 86400
    dirs = [d for d in folder.iterdir() if d.is_dir() and not (skip and re.search(skip, d.name))]
    return [f for d in dirs for f in d.rglob("*.jsonl") if f.stat().st_mtime >= start]


# --- all together ---------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--workspace", required=True, type=Path, help="the workspace folder that holds .orch/tickets"
    )
    ap.add_argument("--repo", default="severinlindenmann/orch")
    ap.add_argument("--since", required=True, help="first day, YYYY-MM-DD")
    ap.add_argument("--until", required=True, help="last day, YYYY-MM-DD")
    ap.add_argument(
        "--transcripts", type=Path, help="folder with the Claude Code conversations, for the cost"
    )
    ap.add_argument("--skip", default="", help="conversation folders to leave out (regular expression)")
    a = ap.parse_args(argv)
    here = Path(__file__).resolve().parent.parent
    files = sorted((a.workspace.expanduser() / ".orch" / "tickets").glob("t_*.json"))
    if not files:
        raise SystemExit(f"No tickets in {a.workspace}: give the folder that holds .orch.")
    out: dict = {"since": a.since, "until": a.until}
    out["tickets"] = ticket_numbers([read_ticket(f) for f in files], a.since, a.until)
    pool, parts, jobs = None, None, []
    if a.transcripts:  # read beside the GitHub calls: both take a while
        jobs = [
            (str(f), a.since, a.until) for f in conversations(a.transcripts.expanduser(), a.skip, a.since)
        ]
        pool = ProcessPoolExecutor(min(4, os.cpu_count() or 1))
        parts = pool.map(read_conversation, jobs, chunksize=8)
    prs = fetch_prs(a.repo)
    groups = [
        p["number"]
        for p in prs
        if p["head"].startswith(QUEUE_BRANCH) and inside(p["created_at"], a.since, a.until)
    ]
    out["pull_requests"] = pr_numbers(prs, a.since, a.until)
    out["queue"] = queue_numbers(prs, fetch_checks(a.repo, groups), a.since, a.until)
    out["reverts"] = revert_commits(str(here), a.since, a.until)
    if pool:
        sys.path.insert(0, str(here / "workspace" / "src"))
        from orch.usage import price

        cost = cost_numbers([r for part in parts for r in part], price)
        pool.shutdown()
        merged = out["pull_requests"]["merged_into_develop"]
        cost["conversation_files"] = len(jobs)
        cost["usd_per_merged_pr"] = round(cost["list_price_usd"] / merged, 2) if merged else None
        out["cost"] = cost
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
