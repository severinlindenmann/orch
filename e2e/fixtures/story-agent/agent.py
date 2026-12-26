#!/usr/bin/env python3
"""The scripted helper of the story run (e2e/scenarios_story.py, MSG-STORY): one ticket from New ticket to Done.

    agent.py --log <file> --peer <workspace id> --pulls <json file> [prompt ...]

It never calls a model. Each start reads the ticket and does the one next part of the story, so a start orch makes
at an unexpected moment changes nothing:

1. no task yet: three tasks; "build" is done with the ticket's pull request as its result; the question for the
   other workspace goes out by relay on this ticket (`orch relay send <peer> ... --ticket <t>`);
2. the other workspace's answer is on the ticket: the second task is done with that answer as its note, and the
   person gets one Merge card for the pull request (`orch ask --link --open <pull request> --merge`);
3. the Merge card is answered: the last task is done, the summary is written, the ticket goes to Check.

`--pulls` is a JSON object {words of the ticket title: {"pull": address, "tag": word}}, written by the scenario:
which made-up pull request belongs to which ticket, and the word that marks its question. One line per event goes to the log ("start: ...", "part: 1 ...", "cmd: <rc> ...").
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

QUESTION = "Story question ({tag}): which plant goes on the cover?"
ANSWERED = "Answer from "
TASKS = ("Build the change", "Ask the other workspace which plant goes on the cover", "Put the change live")


def main() -> int:
    argv = sys.argv[1:]
    opts = {"--log": "", "--peer": "", "--pulls": ""}
    while argv and argv[0] in opts:
        opts[argv[0]] = argv[1]
        argv = argv[2:]
    prompt = " ".join(argv) if argv else sys.stdin.read()

    def log(kind: str, text: str) -> None:
        if opts["--log"]:
            with open(opts["--log"], "a", encoding="utf-8") as f:
                f.write(f"{kind}: {' | '.join(str(text).split(chr(10))).strip()}\n")

    def orch(*args: str) -> subprocess.CompletedProcess:
        cmd = shlex.split(os.environ.get("ORCH_CMD", "orch")) + list(args)
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        log("cmd", f"{r.returncode} orch {' '.join(args)[:160]} -> {(r.stderr or r.stdout).strip()[-240:]}")
        return r

    tid = os.environ.get("ORCH_TICKET")
    if not tid:
        m = re.search(r"\bt_[a-z0-9]{6,16}\b", prompt)
        tid = m.group(0) if m else None
    log("start", f"{tid or '-'} {prompt[:400]}")
    if not tid:
        return 0
    shown = orch("ticket", "show", tid, "--json")
    if shown.returncode != 0:
        return 0
    t = json.loads(shown.stdout)
    try:
        with open(opts["--pulls"], encoding="utf-8") as f:
            mine = next((v for k, v in json.load(f).items() if k in str(t.get("title") or "")), None)
    except (OSError, ValueError):
        mine = None
    pull = (mine or {}).get("pull")
    if t.get("general") or not pull or t.get("status") in ("done", "dropped"):
        log("part", f"0 {tid}: not a story ticket, nothing to do")
        return 0
    tasks = {c["id"]: c for c in t.get("checklist") or []}
    done = [c["id"] for c in t.get("checklist") or [] if c.get("done")]
    history = " ".join(str(h.get("text") or "") for h in t.get("history") or [])
    merge = [
        q for q in t.get("questions") or [] if isinstance(q.get("action"), dict) and q["action"].get("merge")
    ]

    if not tasks:
        log("part", f"1 {tid}: build, then ask the other workspace")
        for text in TASKS:
            orch("check", "add", tid, text)
        orch("check", "start", tid, "c1")
        orch("ref", "add", tid, pull)
        orch("check", "done", tid, "c1", "--summary", "The change is built.", "--note", "Built as a pull request.",
             "--pr", pull, "--command", "make test")  # fmt: skip
        orch("check", "start", tid, "c2")
        orch("relay", "send", opts["--peer"], QUESTION.format(tag=mine["tag"]), "--ticket", tid)
    elif "c2" not in done and (ANSWERED in history or ANSWERED in prompt):
        log("part", f"2 {tid}: the answer is here, ask the person to put it live")
        said = re.search(re.escape(ANSWERED) + r".{0,200}", history + " " + prompt)
        orch("check", "done", tid, "c2", "--summary", "The other workspace answered.",
             "--note", (said.group(0) if said else "answered")[:200])  # fmt: skip
        orch("check", "start", tid, "c3")
        orch("ask", tid, "Put the plant cover change live?", "--link", "Plant cover change", "--open", pull,
             "--merge", "--then", "The change goes live and this ticket goes to Check")  # fmt: skip
    elif "c2" in done and "c3" not in done and merge and all(q.get("answer") is not None for q in merge):
        log("part", f"3 {tid}: merged, finish")
        orch("check", "done", tid, "c3", "--summary", "The change is live.", "--note", "The pull request is merged.",
             "--pr", pull)  # fmt: skip
        orch("ticket", "summary", tid, "Built, the other workspace picked the plant, the change is live.")
        orch("ticket", "status", tid, "review")
    else:
        log("part", f"- {tid}: nothing to do now (done {done}, merge cards {len(merge)})")
    log("end", tid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
