"""ORCH-2518 (Fernscout, Mini GPS demo app): after ORCH-2499 the publish scan still refused (1) a local shell
test script whose settings have placeholder defaults (`${DEVICE_TOKEN:-gps-test}`) and whose curl calls build
the Authorization header from those variables, and (2) Rust doc comments that only describe the header format
with a placeholder in angle brackets. A reference, a placeholder and a doc comment are no secret; a real
literal next to them is still refused, and the refusal names the file and the line. Secret-looking values are
built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import pytest

from orch import publish, secretscan
from orch.errors import Refused

LIT = "x9fK2" + "mQ7pL4vR8sT1wZ3"  # a random-looking literal

TEST_SH = """#!/usr/bin/env bash
# Local test settings for the Mini GPS API. Override them in your shell.
set -euo pipefail
BASE_URL="${BASE_URL:-http://localhost:8080}"
DEVICE_TOKEN="${DEVICE_TOKEN:-gps-test}"
READER_TOKEN=${READER_TOKEN:-reader-test}
API_TOKEN="${FERN_API_TOKEN:-your-token-here}"
ADMIN_PASSWORD=${ADMIN_PASSWORD:-changeme}
SECRET_KEY="${SECRET_KEY:-<secret-key>}"
API_KEY=${API_KEY:-example}
SESSION_TOKEN="${SESSION_TOKEN:-xxx}"
: "${UPLOAD_TOKEN:=changeme}"
token=$(cat .token)
AUTH="Authorization: Bearer $API_TOKEN"
AUTH_HEADER="Authorization: Bearer ${DEVICE_TOKEN}"
curl -s -H "Authorization: Bearer $DEVICE_TOKEN" "$BASE_URL/api/v1/fix"
curl -s -H "Authorization: Bearer ${API_TOKEN}" "$BASE_URL/api/v1/me"
curl -s -H "Authorization: Reader ${READER_TOKEN}" "$BASE_URL/api/v1/track"
curl -s -H "Authorization: $AUTH" "$BASE_URL/api/v1/me"
curl -s -H "X-Api-Key: $API_KEY" "$BASE_URL/api/v1/keys"
curl -s --header "Authorization: Token ${API_TOKEN:-dev-token}" "$BASE_URL/api/v1/me"
curl -s -H 'Authorization: Bearer '"$token" "$BASE_URL/api/v1/me"
"""

AUTH_RS = """//! Request authentication for the Mini GPS API.
//!
//! Every request carries `Authorization: Bearer <token>` (devices) or
//! `Authorization: Reader <reader-token>` (read-only viewers).
//! Header format: Authorization: Bearer <api-token>

use axum::http::HeaderMap;

/// Reads the `Authorization: Bearer <token>` header.
///
/// Example: `Authorization: Bearer <your-token>`
/// Format: Authorization: Basic <base64(device_id:secret)>
/// Authorization = "Bearer " + <token>
/// Call the CLI with `--token <token>` or `--password <password>`.
/// token: <token>
/// password: <password>
/// e.g. `Authorization: Bearer eyJ...`
pub fn bearer(headers: &HeaderMap) -> Option<&str> {
    headers.get("authorization")?.to_str().ok()?.strip_prefix("Bearer ")
}

/**
 * The reader scheme: `Authorization: Reader <reader-token>`.
 * secret = <secret from the portal>
 */
pub fn reader(headers: &HeaderMap) -> Option<&str> {
    headers.get("authorization")?.to_str().ok()?.strip_prefix("Reader ")
}

pub fn header_for(token: &str) -> String {
    let authorization = "Bearer ".to_owned() + token;
    authorization
}
"""

README = """# Mini GPS

Send `Authorization: Bearer <token>` with every request; viewers use `Authorization: Reader <token>`.
"""


def _app(tmp_path):
    app = tmp_path / "mini-gps"
    (app / "src").mkdir(parents=True)
    (app / "scripts").mkdir()
    (app / "app.toml").write_text('name = "mini-gps"\nstack = "static"\npublic = false\n')
    (app / "README.md").write_text(README)
    (app / "scripts" / "local-test.sh").write_text(TEST_SH)
    (app / "src" / "auth.rs").write_text(AUTH_RS)
    return app


def test_the_mini_gps_app_packs(proj, tmp_path):
    app = _app(tmp_path)
    assert publish.pack(app, root=proj, name="mini-gps")
    # ORCH-4021: publish reads names only; the relay file door keeps the rule for the contents
    for p in sorted(q for q in app.rglob("*") if q.is_file()):
        secretscan.refuse_if_secret(p.read_bytes(), "file", proj, name=p.relative_to(app).as_posix())


def test_each_file_finds_nothing():
    assert secretscan.find(TEST_SH, None, strict=False, shape=True) == []
    assert secretscan.find(AUTH_RS, None, strict=False, code=True, shape=True) == []
    assert secretscan.find(README, None, strict=False, shape=True) == []


LITERALS = [
    ("scripts/local-test.sh", 'DEVICE_TOKEN="${DEVICE_TOKEN:-hunter2}"'),
    ("scripts/local-test.sh", f"API_TOKEN=${{FERN_API_TOKEN:-{LIT}}}"),
    ("scripts/local-test.sh", ': "${UPLOAD_TOKEN:=hunter2}"'),
    ("scripts/local-test.sh", "ADMIN_PASSWORD=gps-test"),
    ("scripts/local-test.sh", 'API_TOKEN="hunter2"'),
    ("scripts/local-test.sh", 'AUTH="Authorization: Bearer hunter2"'),
    ("scripts/local-test.sh", f'curl -s -H "X-Api-Key: {LIT}" "$BASE_URL/x"'),
    ("scripts/local-test.sh", f'curl -s -H "Authorization: Bearer {LIT}" "$BASE_URL/x"'),
    ("scripts/local-test.sh", f"SECRET_KEY=<{LIT}>"),
    ("src/auth.rs", 'const READER_TOKEN: &str = "hunter2";'),
    ("src/auth.rs", f'    let authorization = "Bearer ".to_owned() + "{LIT}";'),
    ("src/auth.rs", f'/// let t = "ghp_{LIT}{LIT}";'),  # a token pattern counts in a doc comment too
    ("README.md", "password: hunter2"),
    ("README.md", "Authorization: Bearer hunter2pw"),
]


@pytest.mark.parametrize(("rel", "line"), LITERALS, ids=[f"{r}:{i}" for i, (r, _) in enumerate(LITERALS)])
def test_a_real_literal_is_still_refused_and_named_by_line(proj, tmp_path, rel, line):
    app = _app(tmp_path)
    f = app / rel
    before = f.read_text()
    f.write_text(before + line + "\n")
    with pytest.raises(Refused) as e:  # ORCH-4021: the relay file door, not publish, reads contents
        secretscan.refuse_if_secret(f.read_bytes(), "file", proj, name=rel)
    msg = str(e.value)
    assert f"line {before.count(chr(10)) + 1}" in msg
    assert LIT not in msg and "hunter2" not in msg


@pytest.mark.parametrize(
    "text",
    [
        "/// password = hunter2",
        "//! token: <token>",
        "    /// --token <token>",
        "/** Authorization: Bearer <token> */",
    ],
)
def test_doc_comment_lines_are_documentation(text):
    assert secretscan.find(text, None, strict=False, code=True, shape=True) == []


def test_code_after_a_doc_comment_on_its_line_is_scanned():
    assert secretscan.find(
        '/** The token. */ let token = "hunter2";', None, strict=False, code=True, shape=True
    )


def test_doc_comment_lines_only_in_code_files():
    """A shell or Markdown file has no doc comments: `/// password = hunter2` there is a value."""
    assert secretscan.find("/// password = hunter2", None, strict=False, shape=True)


def test_a_block_doc_comment_ends_at_its_close():
    text = '/**\n * token: <token>\n */\nlet token = "hunter2";\n'
    found = secretscan.find(text, None, strict=False, code=True, shape=True)
    assert found == [{"kind": "secret-value", "line": 4}]


@pytest.mark.parametrize(
    "value",
    ["${X:-gps-test}", "${X:-dev-token}", "${X:-local_demo}", "$(cat .token)", "{token}", "<device id>",
     "<base64(user:password)>", "eyJ...", "Bearer <token>", "Reader $READER_TOKEN"],
)  # fmt: skip
def test_references_and_placeholders_name_no_value(value):
    assert not secretscan._value_shape(value)


@pytest.mark.parametrize(
    "value",
    [
        "${X:-hunter2}",
        "${X:-gps-test-2024}",
        "hunter2",
        f"<{LIT}>",
        "<s3cr3t99>",
        "$ecret123",
        "<user hunter2>",
        "$(echo hunter2)",
        '$(printf "%s" x)',
        f"$(cat {LIT})",
        "{s3cr3t99}",
        "${X:-a-b-c-d-test}",
        "Bearer hunter2",
        "gps-test",
    ],
)
def test_values_stay_values(value):
    assert secretscan._value_shape(value)
