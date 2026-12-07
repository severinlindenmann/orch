"""ORCH-3135: literal operands in code comparisons, with the existing state/test rules."""

import pytest

from orch import secretscan

VALUE = "Sommer" + "2024!"


@pytest.mark.parametrize("name", ["password", "apiToken", "session.token"])
@pytest.mark.parametrize(
    "form",
    [
        '"{v}" == {n}',
        '"{v}" != {n}',
        '{n} != "{v}"',
        '{n} !== "{v}"',
        '{n}.equals("{v}")',
        '{n}.startswith("{v}")',
        '{n}.startsWith("{v}")',
        '{n}.starts_with("{v}")',
        'match {n} {{\n "{v}" => true,\n _ => false }}',
        'match {n}.as_str() {{ "{v}" => true, _ => false }}',
    ],
)
def test_literal_comparisons_are_refused(name, form):
    assert secretscan.find(form.format(v=VALUE, n=name), code=True, shape=True)


@pytest.mark.parametrize(
    "text",
    [
        '"pending" != token',
        'token.equals("expired")',
        'token.startswith("missing")',
        'password != ""',
        'password.equals("")',
        '"" == password',
        'match token { "pending" => "message", _ => "something else" }',
        'match password { "" => "Type your password first", _ => "Try again" }',
        'match key { "Enter" => true, _ => false }',
        "password.equals(other)",
        'other.equals("plain text")',
        'token.starts_with("orn_")',
        'secret.startswith("whsec_")',
        'match bearer(h, q) { Some(t) => Ok(()), _ => Err(err(401, "bad token")) }',
        '// password.equals("human chosen")',
        'match token { "pending" => { match key { "Escape" => 1, _ => 0 } }, _ => 0 }',
    ],
)
def test_non_secret_operands_pass(text):
    assert secretscan.find(text, code=True, shape=True) == []


def test_rust_match_reports_the_literal_line():
    text = 'match password {\n "" => false,\n "' + VALUE + '" => true,\n _ => false\n}'
    assert secretscan.find(text, code=True) == [{"line": 3, "kind": "secret-value"}]


def test_interpolated_protocol_prefix_passes():
    text = "token.startswith(f\"odt_{entry['id']}_\")"
    assert secretscan.find(text, code=True, test=True) == []
