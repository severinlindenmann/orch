"""ORCH-3760 (10 Dec UX audit): a ticket title such as "Relay Signatures: 'Turn on' is one click" was refused
as a password or secret value. After a name that holds many things (signature, session, key), a quoted
phrase of plain words is a button or a label, not a value: the line is judged as if the quotes were not
there, so quotes never let through what counts bare. After a password word or a
name that only ever holds a secret (token, secret, api key) the quoted text still counts."""

import pytest

from orch import secretscan

PW = "hunter2" + "xyz"  # made-up values, built at run time
KEY = "x9Kq7Lm2" + "Pz8Rt4Vw"


def hit(text: str) -> bool:
    # how every saved or sent text is checked (refuse_if_secret_in: shape=True)
    return bool(secretscan.find(text, None, strict=False, shape=True))


@pytest.mark.parametrize(
    "text",
    [
        "Relay Signatures: 'Turn on' is one click while 0 of 101 workspaces are valid",
        'Signature: "Looks good" shows on the review',
        "Session: 'Sign in again' is the only button",
        "Keys: 'Add a key' opens the form",
    ],
)
def test_quoted_plain_phrase_after_a_weak_name_passes(text):
    assert not hit(text)


@pytest.mark.parametrize(
    "text",
    [
        f"Signatures: '{KEY}' is the value",
        f"signature: '{KEY}'",
        "signature: 'Basic dXNlcjpwYXNzd29yZA=='",
        f"Session: 'sid {KEY}' was copied",
        f"password: '{PW}'",
        "password: 'correct horse battery staple'",
        "token: 'open sesame now'",
        "api_key: 'plain words here'",
        # outside review: quotes must not let through what counts bare
        "Session: 'sid kqzjxmwpvtrbhdnfglcs'",
        "Authorization: 'OAuth kqzjxmwpvtrbhd'",
        "Relay Signatures: 'Turn on'",
    ],
)
def test_real_values_after_the_same_labels_still_count(text):
    assert hit(text)


@pytest.mark.parametrize(
    "text",
    [
        "Relay Signatures: 'Turn on' is one click while 0 of 101 workspaces are valid",
        "Relay Signatures: 'Turn on'",
        "Session: 'sid kqzjxmwpvtrbhdnfglcs'",
        "Session: 'sid kqzjxmwpvtrbhdnfglcs' was copied",
        "Authorization: 'OAuth kqzjxmwpvtrbhd'",
        "key: 'correct horse battery staple'",
        f"Signature: 'Turn on' {KEY}",
    ],
)
def test_quotes_never_change_the_verdict_of_the_bare_line(text):
    # outside review (Claude API credit): the phrase rule judges the line as if the quotes were not there
    assert hit(text) == hit(text.replace("'", ""))
