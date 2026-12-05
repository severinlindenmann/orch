"""ORCH-2571: the Low notes on the secret scan from the release 55 security reviews (ORCH-2564, ORCH-2565 and
the two reviews of PR 3585). Four were still real: a generated password full of symbols passed after a label
that is no password word when words followed it; a value written after an empty pair of quotes passed; a test
result line after PASS with a plain call or index was refused; an unclosed `/**` turned the value rule off
for the rest of a code file. Secret-looking values are built at run time, so the repo holds no token-shaped
literal."""

from __future__ import annotations

import random
import string

import pytest

from orch import secretscan
from orch.errors import Refused

VALUE = "Kx9" + "mQ2vLp8"  # a made-up password
LITERAL = VALUE + "zR"
PAIR = '"' * 2  # an empty pair of quotes


def shape(text: str, **kw) -> list[dict]:
    return secretscan.find(text, None, strict=False, shape=True, **kw)


# ---------------------------------------------------------------- a generated password after token / key

# sixteen generated characters each, cut in pieces so no line here reads as a value
GENERATED = [
    "aY`']" + "#C_[[" + "=eFm,z",
    "0#zhG" + "iO+)U7" + "`Fk{X",
    "T09`1" + '"!qq!Z' + "<+roX",
    ";v}0[" + "u|jP." + "6}=K}D",
    "=K}DX" + "!=6!l" + "Td~u8]",
    '@]i"E' + "RCC`P" + "wABy)8",
]


@pytest.mark.parametrize("label", ["token", "api key", "key", "api_key"])
@pytest.mark.parametrize("value", GENERATED)
def test_a_generated_password_after_a_label_followed_by_words_is_refused(tmp_path, label, value):
    line = f"{label}: {value} from the vault now"
    assert shape(line), line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")  # a relay text
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(line.encode(), "file notes.txt", tmp_path)  # a relay file send


def test_most_generated_passwords_after_a_label_are_refused():
    """Of 16 printable characters picked at random, fewer than one in six still passes after `token:` with
    words behind it (39% before this change, 95% before ORCH-2566). What still passes has no pair of
    letters or digits that changes case or kind, or holds a plain word; the reason is in `_generated`."""
    rnd = random.Random(2571)
    chars = string.ascii_letters + string.digits + string.punctuation
    made = ["".join(rnd.choice(chars) for _ in range(16)) for _ in range(400)]
    passed = [w for w in made if not shape(f"token: {w} from the vault now")]
    assert len(passed) * 6 < len(made), len(passed)


# quoted code and other words full of symbols after a label: none of these is a generated password
CODE_WORDS = [
    "token: request.headers['authorization']?.split(' ')[1] is read here",
    "key: e.params[0]||1 is the row count",
    "key: $$('[data-close]').forEach(b=>b.close()); closes every dialog",
    "key: a?.b picks the first one set",
    "key: obj['a']['b']['c'] holds the value we need",
    "api_key: os.environ.get('FERN_API_KEY','') is read at start",
    "key: playwright-1.64.1-${{ runner.os }}",
    "token: Option<String> is read at start",
    "key: i{display:block;height:100%;background:var(--brand)} draws the bar",
]


@pytest.mark.parametrize("line", CODE_WORDS)
def test_quoted_code_after_a_label_keeps_passing(tmp_path, line):
    assert not shape(line), line
    secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")


@pytest.mark.parametrize(
    "word",
    [
        "/^[A-Za-z0-9_-]{32}$/",  # a pattern: its a-z and 0-9 are no random letters
        "{at:'2026-11-17T08:01:00Z',",  # a date
        "$$('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());",  # words inside
        "https://example.com/a?b=c&d=e#F1",
        "i=this._vertices.attributesBuffers[this._activeBuffer];let",
        "obj['a']['b']['c']",
    ],
)
def test_code_dates_patterns_and_addresses_do_not_read_as_generated(word):
    assert not secretscan._generated(word), word


# ---------------------------------------------------------------- a value after an empty pair of quotes

DOUBLED_LEAKS = [
    f'password: ""{VALUE}""',
    f"password: ''{VALUE}''",
    f'password: ""{VALUE}"" for root',
    f'DB_PASSWORD=""{VALUE}""',
    f"api_key = {PAIR}{VALUE}{VALUE}{PAIR}",
]
EMPTY_VALUES = [
    'password: ""',
    'SMTP_PASSWORD=""',
    'password: "" + x',
    "password: '',",
    'password: "" # empty',
    'token: ""}',
    "token: ''))",
    'token: """The token of the person."""',
    'password: """',
]


@pytest.mark.parametrize("line", DOUBLED_LEAKS)
def test_a_value_after_an_empty_pair_of_quotes_is_refused(tmp_path, line):
    assert shape(line), line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")


@pytest.mark.parametrize("line", EMPTY_VALUES)
def test_an_empty_value_and_a_docstring_keep_passing(line):
    assert not shape(line), line


# ---------------------------------------------------------------- PASS: a test result with a call or index

RUNNER_LINES = [
    "PASS: foo() works",
    "PASS: foo()",
    "PASS: Vec<u8> round trip",
    "PASS: snapshot[home-1280] matches",
    "PASS: snapshot[home-1280]",
    "PASS: render(page) shows the list again",
]
RUNNER_LEAKS = [
    f"PASS: {VALUE} for root",
    f"PASS: {VALUE}(x) for root",  # the name of the call is a value itself
    f"PASS: load({VALUE}) for root",  # so is a piece inside it
    f"PASS: {VALUE[:3]}%{VALUE[3:6]}&~x for root",
    # a weak password dressed as a call or index: letters and digits mixed inside the brackets
    "PASS: f(Summer2024)",
    "PASS: f(Summer2024!)",
    "PASS: db[Summer2024]",
    "PASS: f(Summer2024) for root",
    "user: root PASS: login(Summer2024)",
    "pass: foo() for root",  # the short form of password that starts its line keeps the password rule
    "pass: Summer(2024) for the admin account",
    "password: Summer(2024) for the admin account",
]


@pytest.mark.parametrize("line", RUNNER_LINES)
def test_a_test_result_with_a_call_or_index_after_capital_pass_passes(tmp_path, line):
    assert not shape(line), line
    secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")
    secretscan.refuse_if_secret(line.encode(), "file notes.md", tmp_path, name="notes.md")


@pytest.mark.parametrize("line", RUNNER_LEAKS)
def test_a_value_after_pass_is_still_refused(tmp_path, line):
    assert shape(line), line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")


# ---------------------------------------------------------------- an unclosed /** in a code file


@pytest.mark.parametrize("opener", ["/**", "/*!", '    """\n/** not a comment in Python'])
def test_an_unclosed_doc_block_does_not_turn_the_value_rule_off(tmp_path, opener):
    text = f'{opener}\n about the module\n\npassword = "{LITERAL}"\n'
    assert shape(text, code=True) == [{"kind": "secret-value", "line": text.count("\n")}]
    for name in ("app.py", "app.js", "app.rs"):
        with pytest.raises(Refused):
            secretscan.refuse_if_secret(text.encode(), f"file {name}", tmp_path, name=name)


def test_a_closed_doc_block_is_still_documentation():
    text = f'/**\n * password = "{LITERAL}"\n */\nlet x = 1;\n'
    assert shape(text, code=True) == []
    assert secretscan.doc_comment_lines(text.splitlines()) == {1, 2, 3}
    # an open block after a closed one: only the closed one counts
    more = text + f'/**\n * never closed\npassword = "{LITERAL}"\n'
    assert secretscan.doc_comment_lines(more.splitlines()) == {1, 2, 3}
    assert [h["line"] for h in shape(more, code=True)] == [7]
