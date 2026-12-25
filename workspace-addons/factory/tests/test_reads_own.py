"""ORCH-5741: Factory works on its orders, their crew and asks; only `reconcile` looks for sub-tickets without its
data. Every other command read all tickets with their whole history (105 MB at 10,000 tickets)."""

import re
from pathlib import Path

import orch_factory


def test_only_reconcile_reads_every_ticket():
    found = []
    for f in sorted(Path(orch_factory.__file__).parent.glob("*.py")):
        name = None
        for line in f.read_text(encoding="utf-8").splitlines():
            if m := re.match(r"def (\w+)", line):
                name = m[1]
            if re.search(r"orchcli\.tickets\(", line):
                found.append(f"{f.stem}.{name}")
    assert found == ["flow.reconcile"]
