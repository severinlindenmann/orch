#!/usr/bin/env python3
"""The scripted helper of the workspace-to-workspace suite (e2e/scenarios_w2w.py, ORCH-2530).

    agent.py --log <file> [--name <workspace name>] [prompt ...]

It does only what orch tells a helper in its prompt, so a step orch forgets to tell is a break the suite sees:

- every "Answer it: orch relay send <ws> ... --ticket <t> --reply-to <m>" line in the prompt (a message another
  workspace sent) is answered with exactly that command, the answer quoting the first words it was shown. A
  text that already is such an answer is not answered again (no ping-pong), and when a result (or a failure)
  of handed-over work is among them nothing is answered: the helper goes on with its own tasks;
- a text a person wrote in Chat from a phone is answered with the `orch chat reply ...` line it comes with
  (ORCH-2551: the one way to answer in Chat; orch sends it to the person who wrote);
- every open task of the ticket is started and finished with a note; when one was open, a small result file is
  written into the ticket's artifacts folder and added to the last task as its result, the summary is written and the ticket goes to
  Review (what the core skill tells every helper for finished work);
- $W2W_AGENT_DIE names a file: while it exists the helper ends at once with exit 1, before any orch call (a dead
  helper, flow F);
- while a file <log>.idle exists the helper ends at once with exit 0 and does nothing (a task its person closes
  before anyone worked it, flow IN6). A file, not a variable: the helper a person's answer starts at once does not
  get the scenario's environment.

One line per event goes to the log: "prompt: ...", "answer: <rc> <ws> <message id> ...", "task: ...",
"review: <rc>", so the suite can read what arrived and what the helper did.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ANSWER = re.compile(
    r'Answer it: orch relay send (ws_[a-z0-9]+) "<answer>"(?: --ticket (t_[a-z0-9]+))? --reply-to (m_[a-z0-9]+)'
)
ARRIVED = re.compile(r"arrived by relay \((m_[a-z0-9]+)(, marked ([a-z]+))?\)")
WORDS = re.compile(r"each line quoted:(.*?)Answer it:", re.S)
PHONE = re.compile(
    r"From ([^:|]{1,80}): (.{1,400}?) \(Phone message (m_[a-z0-9]+)\. .{0,200}?"
    r'To answer in Chat: orch chat reply "<answer>" --ticket (t_[a-z0-9]+) --reply-to (m_[a-z0-9]+)'
)
MARK = "Answer from "


def orch(*args: str) -> subprocess.CompletedProcess:
    cmd = shlex.split(os.environ.get("ORCH_CMD", "orch")) + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


class Log:
    def __init__(self, path: str | None):
        self.path = path

    def __call__(self, kind: str, text: str) -> None:
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(f"{kind}: {' | '.join(str(text).split(chr(10))).strip()}\n")


def messages(prompt: str) -> list[dict]:
    """The relay messages the prompt shows: {id, marked, words, ws, ticket}."""
    out = []
    pos = 0
    while (a := ANSWER.search(prompt, pos)) is not None:
        chunk = prompt[pos : a.end()]
        arrived = list(ARRIVED.finditer(chunk))
        words = WORDS.findall(chunk)
        said = " ".join(w.strip() for w in (words[-1] if words else "").split(">") if w.strip())
        out.append(
            {
                "ws": a.group(1),
                "ticket": a.group(2),
                "id": a.group(3),
                "marked": arrived[-1].group(3) if arrived else None,
                "words": said,
            }
        )
        pos = a.end()
    return out


def answer(log: Log, name: str, m: dict) -> None:
    if m["marked"] == "result" or m["words"].startswith(MARK):
        log("continue", f"{m['id']} {m['marked'] or 'answer'}: {m['words'][:300]}")
        return
    text = f'{MARK}{name}: I read "{m["words"][:160]}"'
    on = ["--ticket", m["ticket"]] if m["ticket"] else []  # none in Chat: the line orch gave, word for word
    r = orch("relay", "send", m["ws"], text, *on, "--reply-to", m["id"])
    log("answer", f"{r.returncode} {m['ws']} {m['id']} {(r.stderr or r.stdout).strip()[-300:]}")


def work(log: Log, name: str, tid: str) -> None:
    r = orch("ticket", "show", tid, "--json")
    if r.returncode != 0:
        log("show-failed", (r.stderr or r.stdout)[-300:])
        return
    t = json.loads(r.stdout)
    todo = [c for c in t.get("checklist") or [] if not c.get("done") and not c.get("wont_do")]
    if not todo or t.get("general"):
        return
    result = None
    folder = orch("ticket", "artifacts-dir", tid).stdout.strip().splitlines()
    if folder:
        result = Path(folder[0]) / "result.md"
        result.parent.mkdir(parents=True, exist_ok=True)
        result.write_text(f"# Result from {name}\n\nAll {len(todo)} tasks are done.\n", encoding="utf-8")
    for n, c in enumerate(todo):
        orch("check", "start", tid, c["id"])
        how = ["--summary", f"{name} did it", "--note", f"done by the scripted helper of {name}"]
        if result is not None and n == len(todo) - 1:  # the last task carries the result file
            how += ["--file", str(result), "--title", f"Result from {name}", "--role", "result"]
        d = orch("check", "done", tid, c["id"], *how)
        log("task", f"{d.returncode} {c['id']} {c.get('text', '')[:80]} {(d.stderr or '').strip()[-200:]}")
    orch("ticket", "summary", tid, f"{name} finished {len(todo)} task{'' if len(todo) == 1 else 's'}; the result file is result.md.")
    s = orch("ticket", "status", tid, "review")
    log("review", f"{s.returncode} {(s.stderr or s.stdout).strip()[-200:]}")


def main() -> int:
    argv = sys.argv[1:]
    opts = {"--log": None, "--name": "the workspace"}
    while argv and argv[0] in opts:
        opts[argv[0]] = argv[1]
        argv = argv[2:]
    die = os.environ.get("W2W_AGENT_DIE")
    if die and os.path.exists(die):
        return 1
    if opts["--log"] and Path(opts["--log"]).with_suffix(".idle").exists():
        return 0
    prompt = " ".join(argv) if argv else sys.stdin.read()
    log = Log(opts["--log"])
    log("prompt", prompt)
    got = messages(prompt)
    result = any(m["marked"] in ("result", "failure") for m in got)
    for m in got:
        if result:  # a result (and its files) of work handed over: go on with the own work, answer nothing
            log("continue", f"{m['id']} {m['marked'] or 'with the result'}: {m['words'][:300]}")
        else:
            answer(log, opts["--name"], m)
    for who, words, mid, gid, _ in PHONE.findall(prompt):  # a person wrote in Chat from a phone
        r = orch("chat", "reply", f'{MARK}{opts["--name"]} for {who}: I read "{words[:120]}"', "--ticket", gid,
                 "--reply-to", mid)
        log("phone-answer", f"{r.returncode} {mid} {(r.stderr or r.stdout).strip()[-300:]}")
    tid = os.environ.get("ORCH_TICKET")
    if not tid:
        m = re.search(r"\bt_[a-z0-9]{6,16}\b", prompt)
        tid = m.group(0) if m else None
    if tid:
        work(log, opts["--name"], tid)
    log("end", tid or "-")
    return 0


if __name__ == "__main__":
    sys.exit(main())
