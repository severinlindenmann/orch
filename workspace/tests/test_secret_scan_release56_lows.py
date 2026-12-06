"""ORCH-2720: two Low notes on the secret scan from the release 56 re-review of PR 3743, both about a password
or token name compared with a literal in program code (ORCH-2597). An empty first literal joined to the real
one with `+` passed, because only the first literal was read. A token compared with one plain state word
(`token === 'pending'`) was refused, which stopped a public app's upload for no secret. Values are built at
run time, so the repo holds no password-shaped literal."""

from __future__ import annotations

import pytest

from orch import secretscan

VALUE = "Sommer" + "2024!"  # a made-up password a person would choose
PAIR = '"' * 2  # an empty pair of quotes
RANDOM16 = "".join(reversed("dsmplrtwnbvxkzhq"))  # made-up letters, built at run time


def code(line: str, **kw) -> list[dict]:
    return secretscan.find(line, None, strict=False, code=True, shape=True, **kw)


@pytest.mark.parametrize(
    "line",
    [
        f'if password == {PAIR} + "{VALUE}": ok()',
        f"if (password === '' + '{VALUE}') login();",
        f'if admin_password == {PAIR}+"{VALUE}":',
        f'if token == {PAIR} + "blue-" + "horse": allow()',
        f'if password == "{VALUE[:3]}" + "{VALUE[3:]}": ok()',  # cut in two: pieces and the whole are read
    ],
)
def test_a_compared_literal_joined_after_an_empty_or_short_one_counts(line):
    assert code(line)


@pytest.mark.parametrize(
    "line",
    [
        f"if (token === {PAIR}) return 'Please sign in again';",  # a text later on the line is not compared
        f"if (password === {PAIR}) show('Type your password first');",
        f"if (token === {PAIR} + suffix) return;",
        "if (apiToken === '' + '') return;",
    ],
)
def test_an_empty_compared_literal_with_no_value_joined_to_it_passes(line):
    assert code(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "if (token === 'pending') wait();",
        'if token == "expired": refresh()',
        "if (apiToken === 'missing') askAgain();",
        "if (session.token == 'revoked') signOut();",
        'if access_token == "invalid" { return Err(Denied) }',
        "if (token === 'unauthenticated') signIn();",  # the longest state word: 15 letters
    ],
)
def test_a_token_compared_with_a_plain_state_word_passes(line):
    assert code(line) == []


@pytest.mark.parametrize(
    "line",
    [
        'if password == "sommer": ok()',  # a password can be one plain word
        "if (adminPassword === 'hunter') login();",
        'if token == "blue-horse": allow()',  # more than one word: a value somebody chose
        "if (apiToken === 'orch-production') allow();",
        'if token == "Pending1": allow()',  # a capital or a digit: no state word
        f'if token == "{VALUE}": allow()',
        f'if token == "{RANDOM16}": allow()',  # 16 lower-case letters: the shape of an app password
        f'if api_key == "{RANDOM16[:11]}": allow()',  # letters without vowels: no word
    ],
)
def test_a_password_or_a_chosen_token_value_still_counts(line):
    assert code(line)
