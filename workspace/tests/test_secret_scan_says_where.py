"""ORCH-3556: a refusal of the secret check names the kind of match and where on the line it is (column, and
the secret name a value stands after), never the value; and a count after a plural name such as sessions is
no secret. The two false hits are from the ORCH-3543 report (written down while making it)."""

import json

import pytest

from orch import secretscan
from orch.errors import Refused

PW = "hunter2" + "xyz"  # a made-up password, built at run time
TOKEN = "Xk29fLq8" + "Zr7Pw3NbQ"  # a made-up random value
GH = "ghp_" + "abcdefghij" * 3 + "0123"  # a made-up GitHub token shape


# the two false hits of the ORCH-3543 report, as they were written
REPORT_TABLE_CELL = "| Claude | sessions=87% | 12 tickets |"
REPORT_JSON_FIELD = json.dumps({"agent": "claude", "sessions": 12, "failed": 3})


@pytest.mark.parametrize("text", [REPORT_TABLE_CELL, REPORT_JSON_FIELD])
def test_the_two_report_false_hits_pass_every_door(text):
    assert secretscan.find(text) == []
    assert secretscan.find(text, shape=True) == []
    secretscan.refuse_if_secret_in(None, {"lines": text}, "What I found part", verb="saved")
    for name in ("report.md", "kinds.json", None):
        assert secretscan.scan_file(text.encode(), name=name) == ([], False)


@pytest.mark.parametrize(
    "text",
    [
        "sessions=87%",
        "| sessions = 40% |",
        "sessions: 12",
        "sessions=3, tickets=4",
        '{"sessions": "12"}',
        "[sessions=12]",
        "max_tokens: 4096",
        '"tokens": 4096,',
        "keys=3",
        "cookies: 2.5%",
        "n_sessions=4",
        '{"activeSessions":3,"ok":true}',
        "a count after a plural name (`sessions=87%`, `| tokens: 4096 |`)",
        "We had sessions=12. Then more.",
        '"sessions=12"',
    ],
)
def test_a_count_after_a_plural_name_is_no_secret(text):
    assert secretscan.find(text) == []
    assert secretscan.find(text, shape=True) == []


@pytest.mark.parametrize(
    "text",
    [
        "session=12",  # one session: its id, even when it is a number
        "sessions=1234567",  # more than six digits: could be an id
        "sessions=12ab",  # not a count
        "sessions=12" + TOKEN,
        "sessions=12.ab" + TOKEN,
        "sessions=12`" + TOKEN,
        '"sessions=12"' + TOKEN,
        "sessions=12." + TOKEN,
        "pin: 1234",
        "pass=1234",
        "secrets=1234",  # a password can be digits
        "credentials=123456",
        "wifi_keys=123456",  # a kind of key, not a count
        "sessions=123456,Zk9fQ2xLmP4vT8",  # glued after the comma: one value
        "tokens: 1234|xK9mQ2vLp7Rt",
        "tokens: 4096 " + TOKEN,  # after `:` the rest of the line is the value
        "otp: 123456",
        f"sessions=12 token={TOKEN}",  # the scan goes on after the count
        json.dumps({"sessions": 12, "token": TOKEN}),
    ],
)
def test_what_stays_a_secret_next_to_counts(text):
    assert secretscan.find(text)
    assert secretscan.find(text, shape=True)


def test_a_refusal_names_the_kind_the_column_and_the_name_never_the_value():
    text = f"first line\n| ok | password={PW} | done |"
    found = secretscan.find(text)
    msg = secretscan.refusal(found, None, text)
    assert msg == (
        "The text has a password or secret value on line 2 at column 17, after the name password. "
        "Remove it and try again."
    )
    assert PW not in msg


def test_a_refusal_after_counts_points_at_the_real_value():
    text = json.dumps({"sessions": 12, "token": TOKEN})
    msg = secretscan.refusal(secretscan.find(text, shape=True), None, text)
    col = text.index(TOKEN)  # the opening quote of the value, counted from 1
    assert f"on line 1 at column {col}, after the name token." in msg
    assert TOKEN not in msg


def test_a_token_pattern_names_its_kind_and_column_with_no_name():
    text = f"use {GH} here"
    msg = secretscan.refusal(secretscan.find(text), None, text)
    assert "a GitHub token on line 1 at column 5." in msg
    assert GH not in msg and "after the name" not in msg


def test_a_saved_field_refusal_names_the_place():
    body = {"facts": ["Asked by Anna", f"login: admin password={PW} for staging"]}
    with pytest.raises(Refused) as e:
        secretscan.refuse_if_secret_in(None, body, "What I found part", verb="saved")
    msg = str(e.value)
    assert "in fact 2 at column 23, after the name password, so nothing was saved" in msg
    assert PW not in msg


def test_a_file_refusal_names_the_place_read_as_code():
    data = f"a = 1\nb = 2\nconst token = '{TOKEN}';\n".encode()
    with pytest.raises(Refused) as e:
        secretscan.refuse_if_secret(data, name="app.js")
    msg = str(e.value)
    assert "on line 3 at column 15, after the name token," in msg
    assert TOKEN not in msg


def test_the_place_is_left_out_when_it_cannot_be_told():
    assert secretscan.place("one line", {"kind": "secret-value", "line": 5}) == ""
    assert secretscan.place("nothing here", {"kind": "secret-value", "line": 1}) == ""
    assert secretscan.place("x", {"kind": "stored-key", "line": 1}) == ""


def test_a_flag_value_names_its_flag():
    text = f"run it with --token {TOKEN} please"
    msg = secretscan.refusal(secretscan.find(text), None, text)
    assert "after the name token" in msg and TOKEN not in msg
    # without the text the refusal keeps its old words
    msg = secretscan.refusal([{"kind": "secret-value", "line": 3}])
    assert msg == "The text has a password or secret value on line 3. Remove it and try again."
