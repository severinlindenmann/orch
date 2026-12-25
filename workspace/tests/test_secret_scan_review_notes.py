"""ORCH-6067: `orch check done --file` refused review notes. Two shapes: a place in a program file
(`secretrun.py:412`) and a label quoted alone (`token=` in a code span, then words about it). The lines are
taken from real refused notes. Secret-looking values are built at run time, so the repo holds no token-shaped
literal."""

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
    "still refused were a `password:` label and more",
    "still refused were a `password:` after",
    "both `://` and `token=` are refused by the old rule.",
    "the answer mentions a `?token=` parameter. a later line",
    "cannot be mixed up (the `sid:` prefix; a shared session",
]

STILL_SECRET = [
    f"password: {PW}",
    f"`password: {PW}`",
    f"`password:` {PW}",
    f"`password:` is {PW}",
    f"`password:` value {PW}",
    "`password:` hunter2",
    "`password:` Sunshine",
    "`token=`abc123",
    f"secretrun.py: {PW}",
    f"secretrun.py:{PW}",
    "password: 412",
    "db_password:12345",
    "secretrun.py:412x",
    # the security review of this change: a word about the label must not let a value behind it through
    "`password:` value Sunshine",
    "`password:` the Sunshine",
    "`password:` label Sunshine",
    "`password:` label 482913",
    "`password:` label is Zq!vP$wmeTr",
    f"`password:` label is in the vault as {PW}",
    f"`token=` are refused, this one is {PW}",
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
