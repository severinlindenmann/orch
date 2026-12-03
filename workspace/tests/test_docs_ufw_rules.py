"""Every ufw rule in the docs has the order ufw accepts: an interface clause (`in on` / `out on`) comes right
after allow/deny, before from/to/port/proto. ufw refuses the other order with "Invalid interface clause"
(ORCH-2911: a pasted block of publish host rules stopped halfway on Ubuntu 24.04)."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RULE = re.compile(r"\bufw\s+(?:route\s+)?(?:allow|deny|reject|limit)\b(?P<rest>[^#`\n]*)")
INTERFACE = re.compile(r"\b(?:in|out)\s+on\b")
TARGET = re.compile(r"\b(?:from|to|port|proto)\b")


def _bad_order(rest):
    """True when an interface clause comes after a from/to/port/proto clause."""
    iface = [m.start() for m in INTERFACE.finditer(rest)]
    target = TARGET.search(rest)
    return bool(iface and target and max(iface) > target.start())


def _rules():
    for path in sorted(REPO.glob("**/*.md")):
        if any(part in {"node_modules", ".git", "target"} for part in path.parts):
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for m in RULE.finditer(line):
                yield f"{path.relative_to(REPO)}:{n}", m.group("rest")


def test_order_check_tells_the_two_forms_apart():
    assert _bad_order(" from 10.213.0.0/16 out on eth0")
    assert _bad_order(" to any port 22 in on wt0")
    assert not _bad_order(" out on eth0 from 10.213.0.0/16")
    assert not _bad_order(" in on kiri0 out on eth0")
    assert not _bad_order(" in on kiri0 to 10.0.0.0/8")
    assert not _bad_order(" from 10.213.0.0/16 to 169.254.0.0/16")


def test_every_ufw_rule_in_the_docs_puts_the_interface_first():
    rules = list(_rules())
    assert any("publish.md" in where for where, _ in rules), "the publish host rules were not found"
    bad = [f"{where}: ufw ...{rest.rstrip()}" for where, rest in rules if _bad_order(rest)]
    assert not bad, "interface clause must come before from/to:\n" + "\n".join(bad)
