#!/usr/bin/env python3
"""A fake agent that is just a command line: the generic adapter's test double.

    agent.py [--silent N | --interactive | --reply TEXT | --ask TEXT] [--show] [prompt ...]

Default (one-shot): reads the prompt (arguments, or stdin when there are none), finds the ticket id in
$ORCH_TICKET or in the prompt, starts and finishes the first open checklist item with `orch`, then exits.
--interactive: stays up, reads one line of input at a time (a live run in tmux) and calls `orch run done`
at start and after each line, which is how a generic agent says "idle". A notice line naming
`orch run input` is followed: the input is read with that command (and logged as the input).
--silent N: sleeps N seconds without any orch call (a quiet agent must keep its claim).
--reply TEXT: one-shot, but its last output line is a JSON result with TEXT as the final reply (a reply that may
ask the person something, ORCH-1760).
--show: one-shot, but first reads the ticket as a person reads it (`orch ticket show <id>`, plain text) and
logs that text as one "show: ..." line (R2.6: a new answer is printed first).
--ask TEXT: one-shot, the whole F2 loop over two runs (R2.1-R2.6, ORCH-2069). First run: asks TEXT (options yes/no,
yes recommended) and, while it waits, still finishes the first open item (R2.6). A run while the question is open
does nothing. The run after the answer: finishes every open item with the answer in its evidence note and sets the
ticket done.

$ORCH_CMD names the orch command (default: orch). $ORCH_TEST_AGENT_LOG (or $GENERIC_AGENT_LOG), when set, gets one line per prompt or
input line ("prompt: ..." / "input: ...") so tests can count what arrived.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time


def orch(*args: str) -> subprocess.CompletedProcess:
    cmd = shlex.split(os.environ.get("ORCH_CMD", "orch")) + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def log(kind: str, text: str) -> None:
    path = os.environ.get("ORCH_TEST_AGENT_LOG") or os.environ.get("GENERIC_AGENT_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{kind}: {text.strip().replace(chr(10), ' | ')}\n")


def log_env() -> None:
    log("env", " ".join(os.environ.get(k, "-") for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT")))


def ticket_of(text: str) -> str | None:
    if os.environ.get("ORCH_TICKET"):
        return os.environ["ORCH_TICKET"]
    m = re.search(r"\bt_[a-z0-9]{6,16}\b", text)
    return m.group(0) if m else None


def do_work(tid: str, show: bool = False) -> None:
    if show:
        log("show", orch("ticket", "show", tid).stdout)
    r = orch("ticket", "show", tid, "--json")
    if r.returncode != 0:
        return
    for item in json.loads(r.stdout).get("checklist", []):
        if not item.get("done"):
            orch("check", "start", tid, item["id"])
            orch("check", "done", tid, item["id"], "--note", "done by the generic test agent")
            return


def ask_flow(tid: str, text: str) -> None:
    r = orch("ticket", "show", tid, "--json")
    if r.returncode != 0:
        return
    t = json.loads(r.stdout)
    q = next((q for q in t.get("questions", []) if q.get("text") == text), None)
    if q is None:
        orch("ask", tid, text, "--option", "yes", "--option", "no", "--recommend", "yes",
             "--because", "the fake agent always suggests yes", "--by", "agent:fake")
        do_work(tid)
        return
    if q.get("answer") is None:
        return
    for item in t.get("checklist", []):
        if not item.get("done"):
            orch("check", "start", tid, item["id"])
            orch("check", "done", tid, item["id"], "--note", f"answer was {q['answer']}")
    orch("ticket", "summary", tid, "Finished by the generic test agent.", "--by", "agent:fake")
    orch("ticket", "status", tid, "done", "--by", "agent:fake")


def main(argv: list[str]) -> int:
    interactive = "--interactive" in argv
    show = "--show" in argv
    silent = None
    reply = None
    ask = None
    rest = []
    it = iter(argv)
    for a in it:
        if a == "--silent":
            silent = float(next(it))
        elif a == "--reply":
            reply = next(it)
        elif a == "--ask":
            ask = next(it)
        elif a not in ("--interactive", "--show"):
            rest.append(a)
    prompt = " ".join(rest)
    log_env()
    if silent is not None:
        log("prompt", prompt)
        time.sleep(silent)
        return 0
    if interactive:
        tid = ticket_of(prompt)
        print("ready", flush=True)
        if tid:
            orch("run", "done", tid)
        for line in sys.stdin:
            line = line.rstrip("\n")
            if line.strip() == "/exit":
                return 0
            if not line.strip():
                continue
            tid = tid or ticket_of(line)
            if "orch run input" in line and tid:  # orch's notice: the input itself is read with orch
                line = orch("run", "input", tid).stdout.strip() or line
            log("input", line)
            print(f"got: {line}", flush=True)
            if tid:
                orch("run", "done", tid)
        return 0
    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read()
    log("prompt", prompt)
    tid = ticket_of(prompt)
    if tid and ask is not None:
        ask_flow(tid, ask)
    elif tid:
        do_work(tid, show)
    print(json.dumps({"type": "result", "result": reply}) if reply is not None else "done")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
