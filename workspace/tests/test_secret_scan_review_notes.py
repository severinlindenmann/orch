"""ORCH-6067: `orch check done --file` refused review notes that name a place in a program file
(`secretrun.py:412`). The lines are from real refused notes. Secret-looking values are built at run time,
so the repo holds no token-shaped literal."""

from __future__ import annotations

import pytest

from orch import secretscan

PW = "Kx9" + "mQ2vLp8zR"  # made-up password

NOTES = [
    "`workspace/src/orch/secretrun.py:412`.",
    "`/d/` link as a secret.** `workspace/src/orch/secretrun.py:412`.",
    "`tickets.py:752` and `workspace/src/orch/secretrun.py:412`",
    "see secretrun.py:412-420).",
    "`mcpoauth.py:120-188`",
]

STILL_SECRET = [
    f"password: {PW}",
    f"`password:` {PW}",
    f"secretrun.py: {PW}",
    f"secretrun.py:{PW}",
    "password: 412",
    "db_password:12345",
    "secretrun.py:412x",
    "secretrun.py:412=abc",
    # quoted labels stay refused: a plain-word secret behind one can not be told from words about it
    "`password:` label sunshine",
    "`password:` label: correct horse battery",
]


def _hits(line: str) -> list[dict]:
    found = secretscan.find(line, None, strict=False, shape=True)
    assert secretscan.scan_file((line + "\n").encode(), None, name="review.md", strict=False)[0] == found
    return found


@pytest.mark.parametrize("line", NOTES)
def test_review_note_passes(line):
    assert _hits(line) == []


@pytest.mark.parametrize("line", STILL_SECRET)
def test_a_value_is_still_refused(line):
    assert _hits(line) != []
