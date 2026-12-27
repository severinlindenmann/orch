#!/usr/bin/env python3
"""Cuts the full phone suite into parts that take about the same time (ORCH-4972). mobile.yml calls it.

    ci_parts.py plan <parts> [times.json ...]     one JSON line: {"1/3": "<xcodebuild arguments>", ...}
    ci_parts.py times <xcodebuild log> <out.json> how long each UI test class (and all unit tests) took in this run

Parts 2 and up name their UI test classes. Part 1 skips exactly those and runs everything else: the unit tests, its own
classes and any class this script does not know, so no test is ever left out. The classes are dealt out longest first,
each to the part with the least time so far.

The seconds come from ui-times.json beside this script and from the times files of earlier runs, which mobile.yml keeps
after every green full run on develop: of two entries for a class the newer counts, so the cut follows the tests by
itself. A missing or broken times file never stops a run; it only makes the cut less even.
"""

from __future__ import annotations

import datetime
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
UI_TESTS = HERE.parent / "OrchMobileUITests"
KNOWN = HERE / "ui-times.json"
UNIT = "unit"  # all of OrchMobileTests: they always run in part 1
# ORCH-3330: these skip every test without their harness, but each still starts the runner, and a runner crash on a busy
# Mac was then blamed on a skipped test. They run where their harness is set (mobile.yml w2w, the real-relay lane).
HARNESS = ("RealRelayE2ETests", "RealRelayUITests", "SignedTwoWorkspacesE2ETests", "W2WPhoneE2ETests")
CLASS = re.compile(r"^(?:@\w+ )*(?:final )?class (\w+)\s*:\s*XCTestCase\b", re.MULTILINE)
ENDED = re.compile(
    r"^Test Case '-\[(OrchMobile\w*Tests)\.(\w+) \w+\]' (?:passed|failed|skipped) \(([0-9.]+) seconds\)", re.MULTILINE
)

# the unit tests run first: what they cost is the time until the UI tests start, more than their own seconds add up to
UNIT_CLOCK = re.compile(
    r"^Test Suite 'OrchMobileTests\.xctest' started at ([0-9 :.-]+)\.$.*?"
    r"^Test Suite 'OrchMobileUITests\.xctest' started at ([0-9 :.-]+)\.$",
    re.MULTILINE | re.DOTALL,
)


def classes(folder: Path = UI_TESTS) -> list[str]:
    found = {c for f in folder.glob("*.swift") for c in CLASS.findall(f.read_text(encoding="utf-8"))}
    return sorted(found - set(HARNESS))


def seconds(files: list[Path]) -> dict[str, float]:
    """The newest known seconds of each class."""
    read = []
    for f in files:
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
            read.append((str(doc["at"]), {str(k): float(v) for k, v in doc["seconds"].items()}))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"times not used: {f.name}: {type(e).__name__}", file=sys.stderr)
    out: dict[str, float] = {}
    for _, known in sorted(read, key=lambda r: r[0]):
        out.update(known)
    return out


def deal(names: list[str], secs: dict[str, float], parts: int) -> list[list[str]]:
    usual = statistics.median([secs[n] for n in names if n in secs] or [60.0])  # a class not measured yet
    total = [secs.get(UNIT, 0.0)] + [0.0] * (parts - 1)
    out: list[list[str]] = [[] for _ in range(parts)]
    for n in sorted(names, key=lambda n: (-secs.get(n, usual), n)):
        k = total.index(min(total))
        out[k].append(n)
        total[k] += secs.get(n, usual)
    for k, mine in enumerate(out):
        print(f"part {k + 1}/{parts}: {total[k] / 60:.1f} min expected, {len(mine)} UI classes", file=sys.stderr)
    return out


def plan(parts: int, files: list[Path]) -> dict[str, str]:
    dealt = deal(classes(), seconds([KNOWN, *files]), parts)
    named = [n for part in dealt[1:] for n in part]
    out = {f"1/{parts}": " ".join(f"-skip-testing:OrchMobileUITests/{n}" for n in sorted([*HARNESS, *named]))}
    for k, part in enumerate(dealt[1:], 2):
        out[f"{k}/{parts}"] = " ".join(f"-only-testing:OrchMobileUITests/{n}" for n in sorted(part))
    return out


def times(log: str, at: str) -> dict:
    secs: dict[str, float] = {}
    for bundle, name, s in ENDED.findall(log):
        key = name if bundle == "OrchMobileUITests" else UNIT
        secs[key] = secs.get(key, 0.0) + float(s)
    if m := UNIT_CLOCK.search(log):
        start, end = (datetime.datetime.strptime(t, "%Y-%m-%d %H:%M:%S.%f") for t in m.groups())
        secs[UNIT] = max(secs.get(UNIT, 0.0), (end - start).total_seconds())
    return {"at": at, "seconds": {k: round(v, 1) for k, v in sorted(secs.items())}}


def main(args: list[str]) -> int:
    if len(args) >= 2 and args[0] == "plan" and args[1].isdigit() and int(args[1]) >= 1:
        print(json.dumps(plan(int(args[1]), [p for p in map(Path, args[2:]) if p.exists()])))
        return 0
    if len(args) == 3 and args[0] == "times":
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: UP017 (a Mac's own Python is 3.9)
        doc = times(Path(args[1]).read_text(encoding="utf-8", errors="replace"), now)
        Path(args[2]).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
