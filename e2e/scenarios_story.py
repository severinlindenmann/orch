"""The story run (MSG-STORY, focus point F7 of 24 Dec 2026): one ticket from New ticket to Done across two real
workspaces, every person step a click in the real dashboard page, once on a computer (1280) and once on a phone
(390 wide).

    sh e2e/run.sh MSG-STORY          pictures and report.md in e2e/out/story (or $E2E_SHOTS/story)

It needs Playwright with Chromium (PW_DIR=<folder with node_modules/playwright>; skipped without it, in CI red)
and builds the relay and publish servers first. About 5 minutes once they are built.
On a spare computer (skill extra-power; clickthrough/spare.cjs puts the pinned Playwright there and says its folder):
`extra-power run --name story -- sh -c 'PW_DIR=$(node workspace-addons/dashboard/clickthrough/spare.cjs) sh e2e/run.sh MSG-STORY'`,
then `extra-power fetch story e2e/out/story`.

Where it runs by itself (docs/ci-checks.md): on every pull request that touches the relay path or the dashboard
(e2e-story.yml, shown) and in the nightly full e2e (part `long`).

Management (A) and Fernscout (B) are the workspaces of scenarios_w2w.net: real orch, the real local relay, the
automation add-on, one pass = `orch automation run --once`. Both serve their dashboard. A's helper is the scripted
e2e/fixtures/story-agent/agent.py, B's the scripted w2w helper; GitHub is a stand-in `gh` that answers only for the
made-up repository standin/story and records the merge it was asked for.

The story, per width (story_walk.cjs does the clicks):

  1. A, page: New ticket, the request, Start now. A's helper builds (a pull request) and asks B by relay.
  2. B's pass. B, page: the new request's card on Review, Work on it. B's pass: its helper answers.
  3. A's pass: the answer is on A's ticket; A's helper asks the person to put the change live (a Merge card).
  4. A, page: Review, Put it live. The stand-in gh merged exactly the shown commit. A's pass: the helper finishes.
  5. A, page: Review, Close it. The ticket is Done on the page, after a reload and in its file; both Chats show
     the question and the answer.

B's ticket stays open, waiting on A, when the second width starts: A's next question must still be a new request
with its own card, and B's helper starts only after Work on it (ORCH-5735).

Every step is tried even when an earlier one failed (the harness then does that step as the person would with
the CLI and says so), so one run lists every fault. The scenario is red when any fault was met."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import lib
from lib import Fail, Skip, check, free_port, scenario, wait_for
from scenarios_w2w import F, M, net

HERE = Path(__file__).parent
AGENT = HERE / "fixtures" / "story-agent" / "agent.py"
REPO = "https://github.com/standin/story/pull/"
WIDTHS = {"desk": 1280, "phone": 390}
# Breaks this run met that have their own ticket: (words of the fault, ticket). Said, never red. Delete a line when
# its ticket is fixed: the step then has to pass.
KNOWN: tuple[tuple[str, str], ...] = ()

# GitHub is never reached. The stand-in answers the few questions orch asks about a pull request of standin/story
# (open, green, one head commit per number) and "merges" by writing a line; a merged one then says MERGED.
GH = """#!{python}
import json, os, re, sys
from pathlib import Path
D = Path(os.environ["HOME"])
argv = sys.argv[1:]
line = " ".join(argv)
with open(D / "story-gh.log", "a") as f:
    f.write(line + "\\n")
if argv[:2] == ["api", "user"]:
    print("standin"); sys.exit(0)
m = re.search(r"https://github\\.com/standin/story/pull/([0-9]+)", line)
if not m:
    print("not found", file=sys.stderr); sys.exit(1)
n = m.group(1)
head = "c0ffee" + n.rjust(34, "0")
merged = D / ("story-merged-" + n)
state = "MERGED" if merged.exists() else "OPEN"
check = {{"name": "test", "status": "COMPLETED", "conclusion": "SUCCESS"}}
if argv[:2] == ["pr", "view"] and "reviewDecision" in line:
    print(state + "\\t\\t" + head)
elif argv[:2] == ["pr", "view"] and "isDraft" in line:
    print(json.dumps({{"state": state, "isDraft": False, "headRefOid": head, "statusCheckRollup": [check]}}))
elif argv[:2] == ["pr", "view"] and "statusCheckRollup" in line:
    print(json.dumps({{"statusCheckRollup": [check]}}))
elif argv[:2] == ["pr", "merge"]:
    merged.write_text(line + "\\n")
else:
    print("stand-in gh: not answered: " + line, file=sys.stderr); sys.exit(1)
"""


def head_of(number: int) -> str:
    return "c0ffee" + str(number).rjust(34, "0")


@scenario("MSG-STORY", slow=True, local_only=True)
def story(e):
    """One ticket from New ticket to Done across two workspaces, by clicks in both dashboards, at 1280 and at 390."""
    from scenarios_look import _real_home, find_node, find_pw_dir

    pw, node = find_pw_dir(), find_node(e.path)
    if not pw or not node:
        why = "no Playwright (PW_DIR) or no node on this machine"
        # in CI a story that did not run is never a green check
        raise Fail(why) if os.environ.get("CI") else Skip(why)
    out = Path(os.environ["E2E_SHOTS"]) / "story" if os.environ.get("E2E_SHOTS") else HERE / "out" / "story"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*"):
        if old.is_file():
            old.unlink()
    report = out / "report.md"
    faults: list[str] = []
    known: list[str] = []
    lines: list[str] = []

    def say(text: str) -> None:
        lines.append(f"{time.strftime('%H:%M:%S')} {text}")
        report.write_text(
            "# Story run MSG-STORY\n\n" + "\n".join(f"- {ln}" for ln in lines) + "\n", encoding="utf-8"
        )
        print(f"MSG-STORY {text}", flush=True)

    def fault(tag: str, text: str) -> None:
        ticket = next((t for needle, t in KNOWN if needle in text), None)
        if ticket:  # a break with its own ticket: said in the report and the result line, never red
            known.append(f"[{tag}] {ticket}: {text}")
            say(f"known break {ticket} [{tag}] {text}")
            return
        faults.append(f"[{tag}] {text}")
        say(f"FAULT [{tag}] {text}")

    # -- the two workspaces, the stand-in GitHub, A's scripted helper, both dashboards --
    home = Path(e.env["HOME"])
    fakes = e.tmp / "story-fakes"  # first on the PATH: before a real gh
    fakes.mkdir(exist_ok=True)
    py = lib.tool_python(e.bin)
    gh = fakes / "gh"
    gh.write_text(GH.format(python=py), encoding="utf-8")
    gh.chmod(0o755)
    e.path = os.pathsep.join([str(fakes), e.path])
    e.env.update(PATH=e.path)
    n = net(e)
    i = n.ids
    pulls = {f"({tag})": {"pull": f"{REPO}{k}", "tag": tag} for k, tag in enumerate(WIDTHS, start=1)}
    pulls_file = e.tmp / "story-pulls.json"
    pulls_file.write_text(json.dumps(pulls), encoding="utf-8")
    alog = e.tmp / "story-agent.log"
    alog.write_text("")
    e.sched_config(M, f'agent = "{py} {AGENT} --log {alog} --peer {i[F]} --pulls {pulls_file} {{prompt}}"')
    bases = {}
    for name in (M, F):
        rc, o, err = e.addon_add(name, "dashboard")
        check(rc == 0, f"{name}: addon add dashboard: {(err or o)[-200:]}")
        port = free_port(e.used_ports)
        p = subprocess.Popen(["orch", "dashboard", "serve", "--port", str(port)], cwd=e.ws(name), env=e.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)  # fmt: skip
        e.pids.append(p.pid)
        e.cleanup.append(lambda p=p: lib.kill_group(p))
        bases[name] = f"http://127.0.0.1:{port}"
        check(lib.wait_http(bases[name] + "/", 30), f"{name}: the dashboard did not start")
    token = ("import sys; from pathlib import Path; from orch import pagelaunch; "
             "print(pagelaunch.write_launch_token(Path(sys.argv[1]), 'dashboard') or '')")  # fmt: skip
    env = {**e.env, "PW_DIR": pw}
    # The run's HOME is a temp folder: name the browsers' real folder. A spare computer keeps them in its admin's
    # /opt/ms-playwright, GitHub's machines and this one in the account's cache (as scenarios_look does).
    real = _real_home()
    caches = (Path("/opt/ms-playwright"), real / "Library/Caches/ms-playwright", real / ".cache/ms-playwright")
    cache = next((str(c) for c in caches if c.is_dir()), "")
    if cache:
        env["PLAYWRIGHT_BROWSERS_PATH"] = cache

    def stage(tag: str, name: str, **more) -> dict:
        """One person's sitting at one page: story_walk.cjs does the clicks and answers one JSON line."""
        cfg = {"out": str(out), "tokcmd": [py, "-c", token], "tag": tag, "width": WIDTHS[tag],
               "ws": {"A": {"base": bases[M], "id": i[M], "dir": str(e.ws(M)), "name": M},
                      "B": {"base": bases[F], "id": i[F], "dir": str(e.ws(F)), "name": F}}, **more}  # fmt: skip
        cfgf = out / "cfg.json"
        cfgf.write_text(json.dumps(cfg), encoding="utf-8")
        try:
            rc, o, err = e.sh([node, str(HERE / "story_walk.cjs"), name, str(cfgf)], env=env, timeout=300)
        except Exception as x:  # noqa: BLE001 - a hung browser is a fault of this step, the story goes on
            fault(tag, f"{name}: the browser step did not end: {repr(x)[:200]}")
            return {}
        try:
            got = json.loads((o.strip().splitlines() or ["{}"])[-1])
        except ValueError:
            got = {}
        if not got:
            fault(tag, f"{name}: the browser step gave no result (rc {rc}): {(err or o)[-300:]}")
        for f in got.get("faults") or []:
            fault(tag, f"{name}: {f}")
        say(
            f"[{tag}] page step {name}: {'ok' if got.get('ok') else 'not ok'} {json.dumps(got.get('vars') or {})}"
        )
        return got

    def a_ticket(tid: str) -> dict:
        return n.ticket(M, tid)

    def helper_idle(ws: str) -> None:
        wait_for(lambda: not list((e.ws(ws) / ".orch/run/tickets").glob("*.json")), 60, 0.3)

    def parts() -> list[str]:
        return [ln for ln in alog.read_text().splitlines() if ln.startswith("part: ")]

    def run(tag: str) -> None:
        number = list(WIDTHS).index(tag) + 1
        title = f"Put a plant on the cover ({tag})"
        question = f"Story question ({tag}): which plant goes on the cover?"

        # 1. A's person writes the ticket and starts the helper; the helper builds and asks B
        got = stage(tag, "create", title=title)
        tid = (got.get("vars") or {}).get("ticket") or ""
        if not tid.startswith("t_"):
            made = [t for t in n.tickets(M) if t["title"].startswith(title)]
            if not made:
                fault(
                    tag,
                    "create: no ticket was made from the New ticket page; the harness makes it with the CLI",
                )
                tid = e.orchj(M, "ticket", "new", title, by="human:e2e")["id"]
            else:
                tid = made[0]["id"]
        started = wait_for(lambda: any(f"part: 1 {tid}" in p for p in parts()), 45, 0.5)
        if not started:
            fault(tag, "create: Start now on the New ticket page did not start the helper within 45 s; "
                       "the harness starts it with `orch run start`")  # fmt: skip
            e.person(M, "run", "start", tid, ok=False)
            wait_for(lambda: any(f"part: 1 {tid}" in p for p in parts()), 45, 0.5)
        helper_idle(M)
        t = a_ticket(tid)
        if not any(c.get("done") for c in t.get("checklist") or []):
            fault(
                tag,
                f"A's helper did not finish its first task: {[c.get('text') for c in t.get('checklist') or []]}",
            )
        sent = [
            ln
            for ln in alog.read_text().splitlines()
            if ln.startswith("cmd: ") and "relay send" in ln and tid in ln
        ]
        if not (sent and sent[-1].startswith("cmd: 0 ")):
            fault(tag, f"A's helper could not send its question to B: {sent[-1:]}")

        # 2. B's pass brings the question; B's person says Work on it on the page; B's helper answers
        n.tick(F)
        asked = [(x, q) for x in n.tickets(F) for q in x.get("questions") or []
                 if q.get("kind") == "relay:request" and q.get("answer") is None]  # fmt: skip
        if len(asked) != 1:
            fault(
                tag,
                f"B has {len(asked)} open new-request cards after its pass, not 1: {[x['title'] for x, _ in asked]}",
            )
        before = len(n.log(F, "answer"))  # before the click: Work on it starts B's helper at once (ORCH-6913)
        stage(tag, "request", title=title, question=question)
        still = [(x, q) for x in n.tickets(F) for q in x.get("questions") or []
                 if q.get("kind") == "relay:request" and q.get("answer") is None]  # fmt: skip
        if still and not wait_for(lambda: not [1 for x in n.tickets(F) for q in x.get("questions") or []
                                               if q.get("kind") == "relay:request" and q.get("answer") is None], 20, 0.5):  # fmt: skip
            fault(
                tag,
                "request: the click on Work on it did not answer B's card; the harness answers with the CLI",
            )
            for x, q in still:
                e.person(F, "answer", x["id"], q["id"], "Work on it", ok=False)
        n.tick(F)
        wait_for(lambda: n.log(F, "answer")[before:], 45, 0.5)
        helper_idle(F)
        ans = n.log(F, "answer")[before:]
        if not (len(ans) == 1 and ans[0].startswith("answer: 0 ")):
            fault(tag, f"B's helper did not answer A's question exactly once: {ans or n.log(F)[-2:]}")

        # 3. A's pass: the answer lands on A's ticket and A's helper asks for the merge
        n.tick(M)
        t = a_ticket(tid)
        if not any("Answer from Fernscout" in str(h.get("text")) for h in t.get("history") or []):
            fault(tag, "B's answer is not in the history of A's ticket after A's pass")
        merge = [
            q
            for q in t.get("questions") or []
            if isinstance(q.get("action"), dict) and q["action"].get("merge")
        ]
        if not merge:
            fault(tag, "A's helper was not started with B's answer (no Merge card); the harness starts it")
            e.person(M, "run", "start", tid, ok=False)
            wait_for(lambda: any(f"part: 2 {tid}" in p for p in parts()), 45, 0.5)
            helper_idle(M)
            t = a_ticket(tid)
            merge = [
                q
                for q in t.get("questions") or []
                if isinstance(q.get("action"), dict) and q["action"].get("merge")
            ]
        if not merge:
            fault(
                tag,
                f"no Merge card on A's ticket; the story stops here: {[ln for ln in alog.read_text().splitlines() if 'ask' in ln][-1:]}",
            )
            return

        # 4. A's person puts it live on the page: the stand-in gh merged exactly the shown commit
        stage(tag, "merge", title=title, ticket=tid, question=question)
        merged = home / f"story-merged-{number}"
        if not wait_for(merged.exists, 30, 0.5):
            fault(
                tag, "merge: after Put it live the stand-in gh was never asked to merge; the story stops here"
            )
            return
        if head_of(number) not in merged.read_text():
            fault(tag, f"merge: gh was asked to merge without the shown commit: {merged.read_text()[:200]}")
        n.tick(M)
        if not wait_for(lambda: a_ticket(tid)["status"] == "review", 20, 0.5):
            fault(
                tag,
                f"after the merge A's pass did not start the helper (ticket is {a_ticket(tid)['status']}); the harness starts it",
            )
            e.person(M, "run", "start", tid, ok=False)
            wait_for(lambda: a_ticket(tid)["status"] == "review", 45, 0.5)
            helper_idle(M)

        # 5. A's person closes it on the page: Done, also after a reload and in the file; both Chats show the exchange
        stage(tag, "close", title=title, ticket=tid, question=question)
        if not wait_for(lambda: a_ticket(tid)["status"] == "done", 30, 0.5):
            fault(tag, f"close: after Close it the ticket file says {a_ticket(tid)['status']}, not done")
        stage(tag, "after", title=title, ticket=tid, question=question)
        late = n.log(F, "answer")[before:]
        if len(late) > max(1, len(ans)):
            fault(tag, f"B's helper answered A's question again later: {late}")
        say(f"[{tag}] story ended: ticket {tid} is {a_ticket(tid)['status']}")

    for tag in WIDTHS:
        try:
            run(tag)
        except lib.Fail as x:
            fault(tag, f"the story stopped: {str(x)[:400]}")
    if faults:  # the run's folder goes with the run: keep what says why beside the report
        for f in (e.tmp / "relay.log", alog, *n.logs.values()):
            if f.is_file():
                shutil.copy(f, out)
        for name in (M, F):
            rc, o, err = e.orch(name, "relay", "key", ok=False)
            say(f"{name}: orch relay key exit {rc}: {' '.join((err or o).split())[:300]}")
    say(f"{len(faults)} fault(s), {len(known)} known break(s)")
    check(not faults, f"{len(faults)} fault(s), all in {report}: " + " || ".join(faults))
    marks = (
        f" [known breaks: {', '.join(sorted({k.split(' ')[1].rstrip(':') for k in known}))}]" if known else ""
    )
    return f"New ticket to Done across two workspaces by clicks, at 1280 and 390; pictures in {out}{marks}"
