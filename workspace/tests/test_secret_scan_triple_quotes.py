"""ORCH-5604: a password or key written in three quotes on the line of its name (TOML's multi-line string,
Python's, the same in a .env or a note) passed every door: three quotes were read as "no value". A text in
three quotes after a secret name is judged as the value it holds, closed on its line, left open, or with the
value on the next line. A docstring, an empty text and an empty pair of quotes stay no value. Secret-looking
values are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import time

import pytest

from orch import secretscan
from orch.errors import Refused

PASSWORD = "Kx9" + "mQ2vLp8" + "z"  # a made-up password: 11 letters and digits
RANDOM = "q7Rz" + "M2xKp9" + "Wd4Lt" + "8Yb3Nc"  # a made-up key: 21 random characters
D3, S3 = '"' * 3, "'" * 3

ON_THE_LINE = [
    f"password = {D3}{PASSWORD}{D3}",
    f"password = {S3}{PASSWORD}{S3}",
    f"api_key = {D3}{RANDOM}{D3}",
    f"token = {D3}{RANDOM}{D3}",
    f"token = {S3}{RANDOM}{S3}",
    f"password: {D3}{PASSWORD}{D3}",
    f"DB_PASSWORD={D3}{PASSWORD}{D3}",
    f"password = {D3}{PASSWORD}",  # the block opens with the value, and closes further down
    f"password = r{D3}{PASSWORD}{D3}",
    f"token: {D3}the key is {RANDOM}{D3}",  # words first: still a value, no docstring
    f"token: {D3}the key is {RANDOM} for now{D3}",
    f"token: {D3}\nthe key is {RANDOM}\n{D3}",
    f"password: {D3}correct horse battery staple{D3}",  # a passphrase after a password word
]
ON_THE_NEXT_LINE = [
    f"password = {D3}\n{PASSWORD}\n{D3}",
    f"password = {S3}\n{PASSWORD}\n{S3}",
    f"api_key = {D3}\n{RANDOM}\n{D3}",
    f"token = {D3}\\\n    {RANDOM}{D3}",  # TOML: a backslash ends the first line
    f"password = {D3}\r\n{PASSWORD}\r\n{D3}",
    f"password: {D3}\n{PASSWORD}\n{D3}",
    f"password = {D3}\n\n{PASSWORD}\n{D3}",  # a blank line first
    f"password = {D3}\\\n\n  {PASSWORD}\n{D3}",  # a backslash, then a blank line
    f"password = {D3}\n<your password>\n{PASSWORD}\n{D3}",  # a placeholder line first
    f"token = {D3}\n$API_TOKEN\n\n{RANDOM}{D3}",
    f"password = {D3}\n" + "\n" * 60 + f"{PASSWORD}\n{D3}",  # far down: a block has no cap
    f"password = {D3}\n<your password>\\{D3}\n{PASSWORD}\n{D3}",  # an escaped quote closes nothing
    f"password = {D3}<your password>\\{D3}{PASSWORD}{D3}",
    f"note = {D3}\nhello\n{D3}; password = {D3}\n{PASSWORD}\n{D3}",  # opens where another block closes
    f"token = {D3}\n$API_TOKEN\n{D3}; password = {D3}\n{PASSWORD}\n{D3}",
    f"some text, then on the same line password = {D3}\n{PASSWORD}\n{D3}",
]
FILE_NAMES = ["config.toml", "notes.md", "notes.txt", ".env", ".env.example"]


def shape(text: str, **kw) -> list[dict]:
    return secretscan.find(text, None, strict=False, shape=True, **kw)


@pytest.mark.parametrize("text", ON_THE_LINE + ON_THE_NEXT_LINE)
def test_a_value_in_three_quotes_is_refused_in_a_text(tmp_path, text):
    assert shape(text), text
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": text}, "message")  # a relay send, a ticket write


@pytest.mark.parametrize("name", FILE_NAMES)
@pytest.mark.parametrize("text", ON_THE_LINE + ON_THE_NEXT_LINE)
def test_a_value_in_three_quotes_is_refused_in_a_file(tmp_path, name, text):
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(("# settings\n" + text + "\n").encode(), f"file {name}", tmp_path)


@pytest.mark.parametrize("text", [ON_THE_LINE[0], ON_THE_LINE[2], ON_THE_NEXT_LINE[0], ON_THE_NEXT_LINE[2]])
def test_a_value_in_three_quotes_stays_refused_in_a_python_file(tmp_path, text):
    with pytest.raises(Refused):
        secretscan.refuse_if_secret((text + "\n").encode(), "file settings.py", tmp_path)


def test_the_value_on_the_next_line_is_reported_on_its_own_line():
    assert shape(f"# settings\npassword = {D3}\n{PASSWORD}\n{D3}") == [{"kind": "secret-value", "line": 3}]
    assert shape(f"# settings\npassword = {D3}{PASSWORD}{D3}") == [{"kind": "secret-value", "line": 2}]
    found = shape(f"password = {D3}\n\n<your password>\n{PASSWORD}\n{D3}")
    assert found == [{"kind": "secret-value", "line": 4}]


NO_VALUE = [
    f"{D3}Return the token of this session.{D3}",  # a docstring that stands alone
    f"def set_password(password, token=None):\n    {D3}Set the password.{D3}\n    return None",
    f"def token():\n    {D3}\n    Return the token.\n    {D3}",
    f"class Token:\n    {D3}A token.{D3}",
    f"    {D3}Read the password from the keychain.\n\n    Never from a file.\n    {D3}",
    f"token: {D3}The token of the person.{D3}",  # words after a label: a docstring, as without the quotes
    f"    token: {D3}\n    The token of the person.\n    {D3}",
    'password: ""',  # an empty pair of quotes
    "password = ''",
    f"password = {D3}{D3}",  # an empty text in three quotes
    f"password = {D3}\n{D3}",
    f"password = {D3}\n\n{D3}",
    f"password = {D3}${{DB_PASSWORD}}{D3}",  # a reference
    f"token = {D3}\n$API_TOKEN\n{D3}",
    f"token = f{D3}{{token}}{D3}",
    f"description = {D3}\nA note on how the sign-in works.\n{D3}",  # no secret name: any text
    f"text = {D3}{PASSWORD}{D3}",
]


@pytest.mark.parametrize("text", NO_VALUE)
def test_a_docstring_an_empty_text_and_a_reference_stay_unrefused(tmp_path, text):
    assert not shape(text), text
    secretscan.refuse_if_secret_in(tmp_path, {"text": text}, "message")
    for name in FILE_NAMES:
        secretscan.refuse_if_secret((text + "\n").encode(), f"file {name}", tmp_path)


def test_a_value_after_the_block_has_closed_is_not_read_as_part_of_it(tmp_path):
    text = f"token = {D3}\n$API_TOKEN\n{D3}\nname = {D3}{RANDOM}{D3}\nmode = {PASSWORD}"
    assert not shape(text)
    secretscan.refuse_if_secret(text.encode(), "file config.toml", tmp_path)


def test_many_names_with_three_quotes_on_one_line_are_judged_fast():
    line = " ".join(f"token: {D3}The token of the person.{D3}" for _ in range(40))
    began = time.monotonic()
    assert not shape(line)
    assert shape(line + f" token: {D3}{RANDOM}{D3}")
    assert time.monotonic() - began < 2


LONG = "x" * 90


@pytest.mark.parametrize("name", ["password_" + LONG, LONG + "_password", LONG + "_password_" + LONG])
def test_a_long_name_is_judged_as_its_own_line_would_be(name):
    """The block is read with a name the scanner would refuse on one line too, however long it is."""
    one_line = bool(shape(f"{name} = {D3}{PASSWORD}{D3}"))
    assert bool(shape(f"{name} = {D3}\n{PASSWORD}\n{D3}")) == one_line


def test_the_same_value_in_one_pair_of_quotes_is_refused_as_before(tmp_path):
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": f'password = "{PASSWORD}"'}, "message")
