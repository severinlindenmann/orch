"""ORCH-6104: a value quoted on its own right after a quoted label (`password:` `hunter2`) passed the check of
saved texts and evidence files: the label's closing quote and the value's opening quote were read as an empty
text. Secret-looking values are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import time

import pytest

from orch import secretscan

PW = "Kx9" + "mQ2vLp8zR"  # made-up password
WORD = "sun" + "shine"

STILL_SECRET = [
    f"`password:` `{PW}`",
    f"`password:``{PW}`",
    f'"password:" "{PW}"',
    f"'password:' '{PW}'",
    f'see `token:` "{PW}"',
    f"'api_key:' `{PW}`",
    f'"API key:" "{PW}"',
    f"`password =` `{PW}`",
    f'"password=" "{PW}"',
    f'echo "Password: " "{PW}"',
    f"`password:` `{WORD}`",
    f"`pin:` '{PW}' for the front door",
    '`secret:` "correct horse battery"',
    f"**`password:`** `{PW}`",
]

NO_SECRET = [
    "`password:` `<your-password>`",
    '"token:" "$API_TOKEN"',
    "`password:` `str`",
    "`secret:` `...`",
    '"password:" "secret:"',
    "`api_key:` `api_key`",
    'read -p "Password: " "$REPLY"',
    "`password:` ``",
    "`token:` `guide-full.png` is a picture",
    "the `session:` 'Turn on' button",
]


def _hits(line: str) -> list[dict]:
    found = secretscan.find(line, None, strict=False, shape=True)
    assert secretscan.scan_file((line + "\n").encode(), None, name="review.md", strict=False)[0] == found
    return found


@pytest.mark.parametrize("line", STILL_SECRET)
def test_a_quoted_value_after_a_quoted_label_is_refused(line):
    assert _hits(line) != []


@pytest.mark.parametrize("line", NO_SECRET)
def test_words_about_a_quoted_label_pass(line):
    assert _hits(line) == []


@pytest.mark.parametrize(
    "line",
    [
        f"don't share 'password:' '{PW}'",
        f'{{"note": "use \\"password:\\" \\"{PW}\\""}}',
        '"password:" "correct-horse-battery-staple="',
        f"`secret:` `<your-secret>` but `password:` `{PW}`",
    ],
)
def test_more_shapes_of_a_value_after_a_quoted_label_are_refused(line):
    assert _hits(line) != []


def test_an_apostrophe_is_no_quoted_label():
    assert _hits("it's the password: '' 'and' more") == _hits("its the password: '' 'and' more")


@pytest.mark.parametrize(
    "line",
    ["'password:' " + "'" * 5000, "'password:' " + "\"'`" * 3000, '"token:" "$A" ' * 200],
    ids=["quotes", "mixed-quotes", "many-labels"],
)
def test_a_line_full_of_quotes_is_checked_quickly(line):
    began = time.monotonic()
    _hits(line)
    assert time.monotonic() - began < 5
