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
        # outside review: sentence end, no space, compound names, links without scheme, JSON, split codes
        (f"Your code is {FAKE}.", "Your code is ••••••."),
        (f"Your code:{FAKE}", "Your code:••••••"),
        (f"otp_code: {FAKE}", "otp_code: ••••••"),
        (f"verification_code={FAKE}", "verification_code=••••••"),
        (f"GET /a/travel/?s={TOK} 302", "GET /a/travel/?s=•••••• 302"),
        (f"GET /auth/magic/{TOK} 302", "GET /auth/magic/•••••• 302"),
        ('{"token":"' + TOK + '"}', '{"token":"••••••"}'),
        ("Your code: 123 456", "Your code: ••••••"),
        ("issued token=abcdefghijklmnop", "issued token=••••••"),
        ("magic=correcthorsebattery", "magic=••••••"),
        ("otp_code=EXAMPLEONLY", "otp_code=••••••"),
        ("Dein Einmal-Passwort: K7P-2QX9", "Dein Einmal-Passwort: ••••••"),
        # ORCH-5538: a number right after the colon of compact JSON, and eight digits written 4 and 4
        ('{"code":' + FAKE + "}", '{"code":••••••}'),
        (
            '{"to":"a@x.test","otp_code":' + FAKE + ',"ttl":15}',
            '{"to":"a@x.test","otp_code":••••••,"ttl":15}',
        ),
        ("{'code':" + FAKE + "}", "{'code':••••••}"),
        ("Code: 4242-4242", "Code: ••••••"),
        ("Code: 4242 4242", "Code: ••••••"),
        ('{"code":"4242-4242"}', '{"code":"••••••"}'),
        ("4242-4242 is your sign-in code", "•••••• is your sign-in code"),
        # JSON logged inside a string keeps its quotes escaped; a quoted name may end in a digit
        (r'msg="{\"code\":' + FAKE + r'}"', r'msg="{\"code\":••••••}"'),
        ('{"msg":"your code","step2":' + FAKE + "}", '{"msg":"your code","step2":••••••}'),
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
        "Failed to decode base64 payload sha256",
        "listening on port 8080, unicode on",
        "code=ECONNREFUSED",
        "verify=false reset=true",
        "postcode 1011 Amsterdam",
        "/Users/someone/workspace/file.txt",
        "version 1.2.3 build 20261214",
        # ORCH-5538: an address and its port stay, also on a line that names a code and in compact JSON
        "sign-in code mailed through 10.0.0.1:8080",
        '{"host":"10.0.0.1:8080","port":8080}',
        '{"msg":"code mailed","host":"10.0.0.1:8080"}',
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
    assert hide_lines(["start", "ready", "loaded:", FAKE]) == ["start", "ready", "loaded:", FAKE]


def test_a_code_alone_near_a_line_that_names_one():
    assert hide_lines(["x", "Your code", FAKE]) == ["x", "Your code", "••••••"]
    assert hide_lines(["x", "Your code:", f"<b>{FAKE}</b>"]) == ["x", "Your code:", "••••••"]
    assert hide_lines(["x", "Your code:", "Hallo", "", FAKE]) == ["x", "Your code:", "Hallo", "", "••••••"]


def test_long_lines_stay_fast():
    import time

    t = time.monotonic()
    for line in ("a." * 50000, "a-" * 50000, "http://x/?" + "a;" * 50000, "code " * 20000, "/a" * 50000):
        hide_line(line)
    assert time.monotonic() - t < 5


def test_a_code_alone_on_the_first_line_read_is_hidden():
    """Security review: the line before the window is not known (more blank lines than the context), so fail closed."""
    assert hide_lines(["", FAKE, "next"]) == ["", "••••••", "next"]
