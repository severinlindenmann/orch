"""Take the real dashboard pictures of the launch kit: one made-up ticket from new to done, in a throwaway home."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = Path(__file__).parent / "shots"
sys.path.insert(0, str(ROOT / "e2e"))
from dash_ci_shots import Home  # noqa: E402

TITLE = "Nightly import stopped on Tuesday"
DONE_WHEN = "Both days are in the report and match the shop."
AGENT = ("--by", "agent:claude")
ANNA = ("--by", "human:Anna")


def shoot(h: Home, ticket: str, *steps: dict) -> None:
    shoot_js = str(Path(__file__).parent / "shoot.cjs")
    steps_json = json.dumps([{"id": ticket, **s} for s in steps])
    subprocess.run(
        ["node", shoot_js, h.start(), steps_json, str(SHOTS)],
        env=dict(os.environ),
        check=True,
    )


def main() -> None:
    base = Path.home() / ".orch-test"  # orch trusts only a home below the person's own
    base.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="launch-kit-", dir=base))
    h = Home(tmp)
    try:
        h.install()
        h.run("git", "init", "-q", "-b", "main")
        h.orch("init")
        h.orch("addon", "add", "dashboard", "--yes", timeout=600)
        for other in ("Spring newsletter for our customers", "Plan the team lunch"):
            h.orch("ticket", "new", other, *ANNA)
        new = h.orchj("ticket", "new", TITLE, *ANNA)
        t, key = new["id"], new["key"]
        asked = "The shop orders of Tuesday and Wednesday are missing in the sales report. Find out why and load them again."
        h.orch(
            "ticket", "tidy", t, TITLE, "--description", asked, "--done-when", DONE_WHEN
        )
        shoot(h, t, {"name": "1-new", "desk": 1})

        for task in (
            "Find out why the import stopped",
            "Fix it, with a test",
            "Load the two missing days",
        ):
            h.orch("check", "add", t, task, *AGENT)
        h.orch("ticket", "status", t, "active", *AGENT)
        cause = "The shop renamed a column; the import stopped on it."
        log = "Import log of Tuesday 02:00: unknown column order_total."
        h.orch("check", "done", t, "c1", "--summary", cause, "--note", log, *AGENT)
        h.orch("check", "start", t, "c2", *AGENT)
        shoot(h, t, {"name": "2-tasks", "desk": 1, "tab": "Tasks"})

        # orch's own answer to a "done" with nothing to show
        no = subprocess.run(
            [str(h.bin / "orch"), "check", "done", key, "c2"],
            cwd=h.ws,
            env=h.env,
            capture_output=True,
            text=True,
            check=False,
        )
        (SHOTS / "terminal.txt").write_text(
            f"$ orch check done {key} c2\n{no.stdout}{no.stderr}", encoding="utf-8"
        )

        fixed = "The import reads both column names; 14 tests pass."
        ran = "pytest tests/test_import.py: 14 passed"
        h.orch("check", "done", t, "c2", "--summary", fixed, "--command", ran, *AGENT)
        question = "Load the two missing days into production now?"
        options = (
            "--option",
            "Load them now",
            "--option",
            "Wait until tonight",
            "--recommend",
            "Load them now",
        )
        h.orch(
            "ask",
            t,
            question,
            *options,
            "--because",
            "A test run matched all 412 orders.",
            *AGENT,
        )
        shoot(
            h,
            t,
            {"name": "3-question", "desk": 1},
            {"name": "3-phone", "scroll": question},
            {"name": "4-answered", "click": "Load them now", "noshot": 1},
        )

        (h.ws / "import-check.txt").write_text(
            "Tuesday   208 of 208 orders match\nWednesday 204 of 204 orders match\n",
            encoding="utf-8",
        )
        h.orch("ticket", "status", t, "active", *AGENT)
        loaded = "Both days loaded: 412 of 412 orders match the shop."
        proof = ("--file", "import-check.txt", "--proves", DONE_WHEN)
        h.orch("check", "done", t, "c3", "--summary", loaded, *proof, *AGENT)
        short = (
            "The import runs again. Both missing days are loaded and match the shop."
        )
        h.orch("ticket", "summary", t, short, *AGENT)
        h.orch("ticket", "status", t, "review", *AGENT)
        shoot(h, t, {"name": "5-review", "desk": 1})
    finally:
        h.stop()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
