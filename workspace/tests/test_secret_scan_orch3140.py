"""ORCH-3140, two Lows of the secret scan after ORCH-2564:

- after a password word, a value that starts like a `$NAME` reference and goes on right after a quote
  (`password: $ABC'<random>`) passed: the quote was read as the end of the reference;
- a text made only of references with a mark between them (`f"{prefix}-{id}"`, `${HOST}:${PORT}`) was refused
  after a secret name though it holds no letter or digit of its own.
"""

import pytest

from orch import publish, secretscan
from orch.errors import Refused

RAND = "x9K" + "qz7" + "Lm2"  # built here, so no line of this file is a value itself

GLUED = [
    f"password: $ABC'{RAND} works on staging now",
    f"password: $ABC'{RAND}' works on staging now",
    f'password: $PW"{RAND} for root',
    f"password: $ABC`{RAND} for the admin account",
    f"password: ${{ABC}}'{RAND} for root",
    f"db_password: $DB'{RAND} on the box",
    f"secret: $S'{RAND[:6]} is the new one",
    f"password: %ABC%'{RAND} for root",
    f'password: <token>"{RAND} for root',
    f"password: {{token}}'{RAND} for root",
    f"password: $ABC's{RAND} for root",
    # a chain of references is judged piece by piece: a value inside one of them is still a value
    'token: "{' + RAND + '}-{id}" is it',
    'token: "<' + RAND + '>-<id>" is it',
    'token: "${X:-' + RAND + '}-${Y}" is it',
    'token: "{prefix}-' + RAND + '" is it',
]


@pytest.mark.parametrize("line", GLUED)
def test_a_value_joined_to_a_reference_by_a_quote_is_refused_everywhere(tmp_path, line):
    assert secretscan.find(line, None, strict=False, shape=True), line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")  # a relay text
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"note": line}, "ticket", verb="saved", strict=True)
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(line.encode(), "file notes.txt", tmp_path)  # a relay file send
    with pytest.raises(Refused):
        publish.scan_files(tmp_path, [("notes.txt", (line + "\n").encode())])  # a publish upload


REFERENCES = [
    # a reference that ends at its quote, as before
    "password: '$PASSWORD' is read at start",
    'password: "$PASSWORD", then go',
    "password: $PASSWORD's value is in the vault",
    "password: <password>'s hash is kept, never the word",
    'body = f"password={pw}".encode()',
    'curl -H "password: $ABC" works',
    "password: $ABC works on staging now",
    # only references, with a mark between them
    'token: f"{prefix}-{id}" is how it is built',
    'key: f"{prefix}-{id}" more words here',
    'key = f"{ticket}:{question}"',
    'token = f"{prefix}-{id}"',
    "password: ${DB_USER}:${DB_PASS} at start",
    'password = "$USER:$PASS"',
    'key = "<code>-<n>"',
]


@pytest.mark.parametrize("line", REFERENCES)
def test_references_keep_passing(tmp_path, line):
    assert secretscan.find(line, None, strict=False, shape=True) == [], line
    secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")
    publish.scan_files(tmp_path, [("notes.txt", (line + "\n").encode())])
