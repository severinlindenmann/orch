"""`orch secret scan` reads a git diff as a diff, not as prose (ORCH-5842): ordinary code in a diff
for a reviewer was refused again and again, while the security review already read it per file."""

from types import SimpleNamespace

import pytest

from orch import cli_secret, secretscan
from orch.errors import Refused

# code that the text rule takes for a secret, built from parts so this file itself passes the scan
NAME, WORD = "pass" + "word", "hunter2" + "xyz"


def diff(path: str, *added: str) -> str:
    head = f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1,{len(added)} @@\n"
    return head + "".join(f"+{line}\n" for line in added)


CODE = diff("app.js", "const t = makeToken(); const auth = t.auth;", "if (e.key === wanted.key) go();")


def scan(tmp_path, text: str, name: str = "change.diff") -> None:
    f = tmp_path / name
    f.write_bytes(text.encode())
    cli_secret._scan(SimpleNamespace(file=f, json=False), tmp_path)


def test_the_code_in_this_case_is_refused_as_plain_text():
    assert secretscan.find(CODE)


@pytest.mark.parametrize("name", ["change.diff", "review.md"])
def test_ordinary_code_in_a_diff_passes(tmp_path, capsys, name):
    scan(tmp_path, "Review this change.\n\n" + CODE, name)
    assert "No secrets found." in capsys.readouterr().out


def test_a_secret_added_by_the_diff_is_refused_with_its_line(tmp_path):
    with pytest.raises(Refused, match="on line 5"):
        scan(tmp_path, diff("app.js", f'const {NAME} = "{WORD}";'))


def test_text_before_the_diff_keeps_the_strict_text_rule(tmp_path):
    line = f"{NAME} = {WORD.rstrip('xyz')}"
    assert secretscan.find(line)
    with pytest.raises(Refused, match="on line 1"):
        scan(tmp_path, line + "\n\n" + CODE)


def test_a_token_in_an_unchanged_line_is_refused(tmp_path):
    token = "ghp_" + "a1B2" * 9
    text = diff("app.js", "go();").replace("+1,1 @@\n", f"+1,2 @@\n // {token}\n")
    with pytest.raises(Refused, match="GitHub token"):
        scan(tmp_path, text)


def test_a_file_with_nul_bytes_is_not_read_as_a_diff():
    assert secretscan.diff_text(CODE.encode() + b"\0") is None
    assert secretscan.diff_text(b"\xff" + CODE.encode()) is None
    assert secretscan.diff_text(b"just words\n") is None
    assert secretscan.diff_text(CODE.encode()) == CODE


def test_a_settings_file_after_a_code_file_keeps_its_unchanged_lines(tmp_path):
    env = diff(".env", "OTHER=1").replace("+1,1 @@\n", f"+1,2 @@\n {NAME.upper()}={WORD}\n")
    with pytest.raises(Refused, match="password or secret"):
        scan(tmp_path, CODE + env)


def test_a_made_up_password_in_a_test_file_of_the_diff_passes(tmp_path, capsys):
    scan(tmp_path, diff("tests/test_login.py", f'{NAME} = "test-{NAME}"'))
    assert "No secrets found." in capsys.readouterr().out


def test_text_after_the_diff_keeps_the_strict_text_rule(tmp_path):
    line = f"{NAME} = {WORD.rstrip('xyz')}"
    with pytest.raises(Refused, match="on line 7"):
        scan(tmp_path, CODE + line + "\n")


def test_a_strong_value_in_a_test_file_of_the_diff_is_refused(tmp_path):
    with pytest.raises(Refused, match="password or secret"):
        scan(tmp_path, diff("tests/test_login.py", f'{NAME} = "Zq8vL2mN4pR7sT1uW3x"'))


def test_a_hunk_shaped_line_before_the_diff_hides_nothing(tmp_path):
    before = f"@@ -1,1 +1,1 @@\n {NAME} = {WORD.rstrip('xyz')}\n"
    with pytest.raises(Refused, match="on line 2"):
        scan(tmp_path, before + CODE)
