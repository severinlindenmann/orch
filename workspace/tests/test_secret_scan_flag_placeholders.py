"""ORCH-2762 (sandbox report 1): a source line quoting the docs' own command, `orch relay connect <address>
--workspace <id>` plus the token option with a `<token>` placeholder, was refused as "a password or secret
value". A long option whose value is an angle placeholder or a plain variable reference names the value and
holds none. Real values after the option stay refused, in every scan mode. The option name is built at run
time so this file stays readable by the scan itself."""

from __future__ import annotations

import pytest

from orch import phone_view, secretscan
from orch.errors import Refused

TOKEN_OPT = "--" + "token"
PW_OPT = "--" + "password"

PLACEHOLDERS = [
    f"orch relay connect <address> --workspace <id> {TOKEN_OPT} <token>",
    f"orch relay connect <address> {TOKEN_OPT}=<token>",
    f"deploy {TOKEN_OPT} <your-token> --env prod",
    f'deploy {TOKEN_OPT} "<your token>" now',
    f"mysql {PW_OPT} <password> db",
    f"deploy {TOKEN_OPT} $ORCH_TOKEN",
    f"deploy {TOKEN_OPT}=${{ORCH_TOKEN}}",
    f"deploy {TOKEN_OPT} %ORCH_TOKEN%",
    f'["deploy", "{TOKEN_OPT}", "<token>"]',
    f'run("deploy {TOKEN_OPT} <token>")',
    f"Call the CLI with `{TOKEN_OPT} <token>`.",
]

VALUES = [
    f"deploy {TOKEN_OPT} hunter2",
    f"deploy {TOKEN_OPT}=hunter2",
    f"deploy {TOKEN_OPT} <s3cr3t99>",  # a value in brackets (a word with a digit)
    f"deploy {TOKEN_OPT}=<s3cr3t99>",
    f"deploy {TOKEN_OPT} <token>hunter2",  # more than the placeholder
    f"deploy {TOKEN_OPT} $hunter2",  # lower case after $: may be a value
    f"deploy {TOKEN_OPT} ${{X:-hunter2}}",  # a default is judged as a value, not taken here
    f"deploy {TOKEN_OPT} <token> {PW_OPT} hunter2",  # the next option still counts
    f'["deploy", "{TOKEN_OPT}", "hunter2"]',
    f"deploy {TOKEN_OPT}=<token> password=hunter2",
]


@pytest.mark.parametrize("line", PLACEHOLDERS)
@pytest.mark.parametrize("shape", [False, True])
def test_a_placeholder_after_a_token_option_is_no_secret(line, shape):
    assert secretscan.find(line, shape=shape) == []
    assert phone_view._scrub_text(line) == line


@pytest.mark.parametrize("line", VALUES)
@pytest.mark.parametrize("shape", [False, True])
def test_a_real_value_after_a_token_option_is_still_refused(line, shape):
    assert secretscan.find(line, shape=shape) == [{"kind": "secret-value", "line": 1}]
    assert "hunter2" not in phone_view._scrub_text(line) and "s3cr3t99" not in phone_view._scrub_text(line)


def test_saved_text_with_the_docs_command_is_saved_and_a_real_value_is_not(tmp_path):
    secretscan.refuse_if_secret_in(None, {"note": PLACEHOLDERS[0]}, "note", verb="saved")
    with pytest.raises(Refused) as e:
        secretscan.refuse_if_secret_in(None, {"note": VALUES[0]}, "note", verb="saved")
    assert "hunter2" not in str(e.value)


def test_a_placeholder_must_end_the_value():
    for line in (f"deploy {TOKEN_OPT} $ORCH.y7Kp2", f"deploy {TOKEN_OPT} <token>.hunter2"):
        assert secretscan.find(line, shape=True) == [{"kind": "secret-value", "line": 1}]


# ORCH-2762 security review: a quoted value that STARTS with a placeholder and goes on is a value.
SUFFIXED = [
    f'deploy {PW_OPT} "<token> hunter2"',
    f'deploy {PW_OPT}="<token> hunter2"',
    f'["deploy", "{PW_OPT}", "<token>,hunter2"]',
    f'deploy {PW_OPT} "${{TOKEN}} hunter2"',
    f"deploy {PW_OPT} '<token> hunter2'",
    f"deploy {PW_OPT}='<token> hunter2'",
    f"deploy {PW_OPT} '$TOKEN hunter2'",
    f'deploy {PW_OPT} "$TOKEN,hunter2"',
    f"['deploy', '{PW_OPT}', '<token>,hunter2']",
    f'deploy {PW_OPT} "<token> hunter2',  # malformed: the quote never closes
    f'deploy {PW_OPT} "<token>',
    f"deploy {PW_OPT} '<token> hunter2",
    f'deploy {PW_OPT} "<token>\' hunter2"',  # mismatched quotes
    f"deploy {PW_OPT} <token>,hunter2",
    f'deploy {TOKEN_OPT}="%TOKEN% hunter2"',
]


@pytest.mark.parametrize("line", SUFFIXED)
@pytest.mark.parametrize("shape", [False, True])
def test_a_placeholder_followed_by_a_literal_in_one_value_is_still_refused(line, shape):
    assert secretscan.find(line, shape=shape) == [{"kind": "secret-value", "line": 1}]
    assert "hunter2" not in phone_view._scrub_text(line)


@pytest.mark.parametrize("shape", [False, True])
def test_a_quote_after_a_placeholder_that_closes_nothing_is_refused(shape):
    for line in (f'deploy {PW_OPT} <token>" hunter2"', f'deploy {PW_OPT} "<token>"" hunter2"'):
        assert secretscan.find(line, shape=shape) == [{"kind": "secret-value", "line": 1}]  # detection only


@pytest.mark.parametrize(
    "line",
    [
        f'deploy {PW_OPT} "<token>" now',
        f"deploy {PW_OPT}='<token>' now",
        f"deploy {PW_OPT} '${{TOKEN}}' now",
        f"deploy {PW_OPT} <token>, then more",
        f"deploy {PW_OPT} <token>.",
        f'["deploy", "{PW_OPT}", "<token>", "x"]',
    ],
)
@pytest.mark.parametrize("shape", [False, True])
def test_a_whole_quoted_placeholder_still_passes(line, shape):
    assert secretscan.find(line, shape=shape) == []
    assert phone_view._scrub_text(line) == line


@pytest.mark.parametrize(
    "line",
    [
        f"Here's the command: deploy {TOKEN_OPT} <token>' hunter2'",
        f'deploy "{TOKEN_OPT} <token>"hunter2',
        f"deploy '{TOKEN_OPT} <token>'hunter2",
        f'deploy {TOKEN_OPT} "<token>"hunter2',
        f'deploy {TOKEN_OPT} "<token>"" hunter2"',
        f"deploy {TOKEN_OPT} '<token>'hunter2",
        f"deploy {TOKEN_OPT} “<token> hunter2”",
        f"deploy {TOKEN_OPT} ‘<token> hunter2’",
    ],
)
def test_concatenated_and_prose_quotes_leave_no_value_visible(line):
    assert secretscan.find(line, shape=True)
    assert "hunter2" not in phone_view.redact(line)


# ORCH-5888: in program code an unquoted list item after the quoted option is a name, not a written value.
NAMES_IN_CODE = [
    f'run("relay", "connect", "{TOKEN_OPT}", rel.token)',
    f'cmd = ["deploy", "{TOKEN_OPT}", token]',
    f'cmd = ["deploy", "{PW_OPT}", self.cfg.password, "--env", "prod"]',
    f'        "{TOKEN_OPT}", relay.token,',
]
WRITTEN_IN_CODE = [
    f'cmd = ["deploy", "{TOKEN_OPT}", "hunter2"]',
    f'cmd = ["deploy", "{PW_OPT}", "swordfish"]',
    f'cmd = ["deploy", "{TOKEN_OPT}", hunter2!x]',
    f'cmd = ["deploy", "{TOKEN_OPT}", 48151623]',
    f"deploy {TOKEN_OPT} hunter2",
    f'run("deploy {TOKEN_OPT} hunter2")',
    f'# args: ["{PW_OPT}", Summer2026]',  # a commented-out value with a digit
]


@pytest.mark.parametrize("line", NAMES_IN_CODE)
def test_a_name_after_a_token_option_in_code_is_no_secret(line):
    assert secretscan.find(line, code=True, program=True, shape=True) == []
    # the phone view cannot know it reads code, and a text that is not code stays strict
    assert phone_view._scrub_text(line) != line
    assert secretscan.find(line, shape=True) != []


@pytest.mark.parametrize("line", WRITTEN_IN_CODE)
def test_a_written_value_after_a_token_option_in_code_stays_refused(line):
    assert secretscan.find(line, code=True, program=True, shape=True) != []


@pytest.mark.parametrize("line", NAMES_IN_CODE)
def test_code_reading_without_a_file_name_stays_strict(line):
    # mixed text read with code=True (the challenger's bundle) and fenced blocks keep the rule
    assert secretscan.find(line, code=True) != []
    assert secretscan.find(f"```python\n{line}\n```", shape=True) != []


@pytest.mark.parametrize(("name", "hit"), [("app.py", False), ("deploy.yaml", True)])
def test_the_file_name_decides_for_a_file(name, hit):
    data = f'args: ["{PW_OPT}", swordfish]\n'.encode()
    assert bool(secretscan.scan_file(data, name=name)[0]) is hit


@pytest.mark.parametrize(("name", "hit"), [("app.py", False), ("page.html", True)])
def test_in_a_diff_only_a_code_file_name_loosens(name, hit):
    # a page's tag attributes are read in code mode, but a page is not program code
    added = f"<a data-run='[\"{PW_OPT}\", swordfish]'>"
    diff = f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -0,0 +1 @@\n+{added}\n"
    assert bool(secretscan.find_in_diff(diff, whole=True)) is hit
