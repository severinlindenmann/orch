"""ORCH-4160: one-time sign-in codes and link tokens in service log lines are hidden; plain lines stay. Fake values."""

import pytest

from orch_services.onetime import hide_line, hide_lines

FAKE = "424242"
TOK = "fa4e0000" * 6


@pytest.mark.parametrize(
    "line,shown",
    [
        (f"your code for Trip 2026: {FAKE}", "your code for Trip 2026: ••••••"),
        (f"A belépési kódod (Fernscout): {FAKE}", "A belépési kódod (Fernscout): ••••••"),
        (f"{FAKE} is your sign-in code", "•••••• is your sign-in code"),
        ("OTP: K7P-2QX9", "OTP: ••••••"),
        ("PIN 4711", "PIN ••••••"),
        (f"https://x.example.test/?signin={TOK}&lang=de", "https://x.example.test/?signin=••••••&lang=de"),
        (f"https://p.example.test/s/abc#k={TOK}", "https://p.example.test/s/abc#k=••••••"),
        (f"https://x.example.test/auth/magic/{TOK}", "https://x.example.test/auth/magic/••••••"),
        (f"https://x.example.test/cb?state=x&next={TOK}", "https://x.example.test/cb?state=x&next=••••••"),
        (f"issued launch_token={TOK}", "issued launch_token=••••••"),
    ],
)
def test_hidden(line, shown):
    assert hide_line(line) == shown


@pytest.mark.parametrize(
    "line",
    [
        "listening on http://127.0.0.1:8080/app",
        "GET /api/trips 200 12ms",
        "process exited with code=0",
        "exit code 1",
        "Error code 404 at 12:30",
        "Code und Link gelten einmal und 15 Minuten.",
        "https://github.com/o/r/pull/5039?tab=files",
        "Server started on port 4000",
        "version 1.2.3 build 20261214",
    ],
)
def test_plain_lines_stay(line):
    assert hide_line(line) == line


def test_a_code_alone_after_a_line_that_names_one():
    assert hide_lines(["Your code:", "", FAKE, "4000 trips loaded"]) == [
        "Your code:",
        "",
        "••••••",
        "4000 trips loaded",
    ]
    assert hide_lines(["loaded:", FAKE]) == ["loaded:", FAKE]


def test_a_code_alone_on_the_first_line_read_is_hidden():
    """Security review: the line before the window is not known (more blank lines than the context), so fail closed."""
    assert hide_lines(["", FAKE, "next"]) == ["", "••••••", "next"]
