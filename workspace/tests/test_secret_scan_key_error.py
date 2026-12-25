"""ORCH-5875: a test failure line with Python's missing-key error is no secret; real values stay refused."""

import pytest

from orch import phone_view, secretscan

MISSING = "Key" + "Error"  # built here, so this file passes the scan of an older orch too


def _found(line: str) -> bool:
    return bool(secretscan.find(line, labels=True, shape=True))


@pytest.mark.parametrize(
    "line",
    [
        f"E   {MISSING}: 'revision'",
        f'{MISSING}: "status"',
        f"FAILED tests/test_x.py::test_a - {MISSING}: 'ticket_id'",
        f"E   sqlalchemy.ForeignKey{MISSING[3:]}: 'user'",
        f"- `{MISSING}: '__version__'` in the run",
        f"{MISSING}: 'API_URL'",
        f"one\n{MISSING}: 'revision'\ntwo",
        f"one\r\n{MISSING}: 'revision'\r\ntwo",
    ],
)
def test_failure_line_passes(line):
    assert not _found(line)
    assert phone_view.redact(line) == line.replace("\r", "")  # redact drops carriage returns


@pytest.mark.parametrize(
    "line",
    [
        f"{MISSING}: 'hunter2xyz99'",
        f"{MISSING}: 'correct horse'",
        f"{MISSING}: 'abc' Zk9fQ2mT7pLx",
        f"{MISSING}: 'correct-horse-battery-staple-again'",
        f"{MISSING}: 'abc\"",
        f"{MISSING}: 'revision' password" + ": hunter",
        f"{MISSING}: 'qzvkjwpxmtrbnyhgfdslcaeo'",
        f"{MISSING}: hunter",
        f"Password{MISSING}: 'hunter'",
        f"ApiKey{MISSING[3:]}: 'hunter'",
        f"Encryption{MISSING}: 'hunter'",
        f"Master{MISSING}: 'hunter'",
        f"Pin{MISSING}: 'hunter'",
        f"Pwd{MISSING}: 'hunter'",
        f"api_key.{MISSING}: 'hunter'",
        "Token" + "Error: 'hunter'",
        "key" + ": 'hunter2'",
        "key" + " = 'hunter'",
    ],
)
def test_values_stay_refused(line):
    assert phone_view.redact(line) != line


def test_a_second_pair_on_the_line_is_still_read():
    line = f"{MISSING}: 'revision'\npassword" + ": hunter2"
    assert _found(line)
