"""ORCH-5205 (report r-1223-0800-t_4tt1cx): a test script that sets a dummy cookie
(`document.cookie='session=1; path=/'`) was refused as evidence when it was not a code file by its name (a
`.command` script, and packed in a zip), while the same line in a `.mjs` file passed. One digit after a
secret name is a flag or a count, and a cookie text of only such pairs and cookie settings holds no secret.
Each case has its real value that must still be found; those are built at run time."""

import io
import zipfile

import pytest

from orch import secretscan

RANDOM = "x9Kq7" + "2LmPz8" + "1TrWv"
PW = "hunter2" + "Kx9"
REPORTED = (
    "    await page.evaluate(\"document.cookie='kept=1; max-age=86400; path=/'; "
    "document.cookie='session=1; path=/'; localStorage.setItem('kept','1')\");"
)


def _hits(text: str, name: str = "notes.md") -> list:
    return secretscan.scan_file(text.encode(), None, name=name, strict=True)[0]


@pytest.mark.parametrize("name", ["Mac browser test.command", "run.sh", "notes.md", "probe.mjs"])
def test_the_reported_line_passes_under_every_file_name(name):
    assert _hits(REPORTED, name) == []


def test_the_reported_script_passes_inside_a_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Mac browser test.command", "#!/bin/sh\n" + REPORTED + "\n")
    secretscan.refuse_if_secret(
        buf.getvalue(), "evidence file", None, verb="saved", strict=True, name="t.zip"
    )


@pytest.mark.parametrize(
    "line",
    [
        "session=1",
        "session: 0",
        "session = 1,",
        "check(token=1)",
        "sid=2; path=/",
        "document.cookie='session=1'",
        'document.cookie = "kept=1";',
        "Cookie: sid=1; theme=2",
        "document.cookie='kept=1; Max-Age=86400; Path=/; SameSite=Lax; Secure'",
        "document.cookie='kept=0; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/'",
    ],
)
def test_a_dummy_digit_is_no_secret(line):
    assert _hits(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "session=" + RANDOM,
        "session=" + PW,
        "session=123456",
        "sid=12; path=/",
        "document.cookie='kept=12; path=/'",
        "password: 1234",
        "pin: 12 " + PW,
        "document.cookie='session=" + RANDOM + "; path=/'",
        "document.cookie='kept=1; session=" + PW + "'",
        "Cookie: sid=1; " + RANDOM,
        "document.cookie='kept=1; path=/" + RANDOM + "'",
        "document.cookie='theme=1'; token=" + RANDOM,
        "document.cookie='kept=1' + '" + RANDOM + "'",
        "token=1," + RANDOM,
        "token=1, " + RANDOM,
        "session=1; " + RANDOM,
        "PIN: 4, 8, 1, 5, 9, 2",
        "password: 4, 8, 1, 5, 9, 2",
        "Cookie: " + RANDOM + "=1",
        "document.cookie='" + RANDOM + "=1; path=/'",
        "document.cookie='kept=1; domain=" + PW + "'",
        "Cookie: sid=1; priority=" + PW,
        "Cookie: kept=1; path=correct-horse-battery",
        "document.cookie='kept=1', '" + PW + "'",
        "password=1;kP9x=vQ",
        "password: 7,Tr4(x!vQ",
        'password="1;kP9x=vQ"',
        "password=1; " + PW + "(",
        "token=1;kP9x=vQ",
    ],
)
def test_a_real_value_is_still_found(line):
    assert _hits(line) != []
