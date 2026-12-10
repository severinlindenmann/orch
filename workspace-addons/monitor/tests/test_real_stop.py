"""With real processes: a stop rule stops the program a helper run started and never its untagged twin."""

import json
import os
import subprocess
import sys
import time

import pytest

from orch_monitor import act, loop, rules, store

pytestmark = [pytest.mark.slow, pytest.mark.skipif(os.name == "nt", reason="POSIX process tree")]

CHILD = "import time; time.sleep(120)  # monitor-test-twin"
HELPER = (
    "import subprocess, sys, time\n"
    f"p = subprocess.Popen([sys.executable, '-c', {CHILD!r}])\n"
    "print(p.pid, flush=True)\n"
    "time.sleep(120)\n"
)


def test_stop_rule_stops_only_the_helpers_program(ws, monkeypatch):
    root, t = ws
    tid = t["id"]
    monkeypatch.setattr(act, "orch_call", lambda r, a, timeout=30: (0, "{}"))
    helper = subprocess.Popen([sys.executable, "-c", HELPER], stdout=subprocess.PIPE, text=True)
    twin = subprocess.Popen([sys.executable, "-c", CHILD])  # same program, started by nobody's helper
    try:
        child_pid = int(helper.stdout.readline())
        from orch import runs
        from orch.procs import pid_started

        rec = {"schema": "orch.run/1", "ticket": tid, "run": "r_real", "pid": helper.pid,
               "pid_started": pid_started(helper.pid), "renewed_at": runs._iso(time.time()), "mode": "oneshot"}  # fmt: skip
        runs.record_path(root, tid).parent.mkdir(parents=True, exist_ok=True)
        runs.record_path(root, tid).write_text(json.dumps(rec))
        r = rules.validate({"id": "r_realstop", "title": "Stop the twin program", "watch": {"programs": "monitor-test-twin"},
                            "when": {"metric": "count", "over": 0}, "then": {"do": "stop"}, "ticket": tid})  # fmt: skip
        r["state"], r["allowed_by"] = "on", "human:test"
        r["allowed_hash"] = rules.content_hash(r)
        store.save_rule(root, r)
        time.sleep(1.2)  # ps etime has 1 s steps
        loop.tick(root)
        deadline = time.time() + 10
        while time.time() < deadline:
            state = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(child_pid)], capture_output=True, text=True, check=False
            ).stdout
            if not state.strip() or "Z" in state:  # gone, or ended and waiting for its parent to reap it
                break
            time.sleep(0.1)
        else:
            pytest.fail(f"the helper's program was not stopped: {store.actions(root)[:3]}")
        assert twin.poll() is None  # the person's twin still runs
        assert helper.poll() is None  # the helper itself is never killed
        done = [a for a in store.actions(root) if a.get("do") == "stop" and a.get("stopped")]
        assert done and done[0]["stopped"] == 1 and done[0]["ticket"] == tid
    finally:
        for p in (helper, twin):
            p.kill()
            p.wait(5)
        subprocess.run(["pkill", "-f", "monitor-test-twin"], check=False)
