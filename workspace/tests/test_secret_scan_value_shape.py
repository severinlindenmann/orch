"""ORCH-2499 (FERN-24) and ORCH-2511 (b): every file scan (publish, relay file sends, evidence files) and
every text that is saved or sent (relay texts, ticket notes, evidence)
reads a secret name's value by its shape.
A comment that names keys, app.toml, a docker app folder (Dockerfile ENV/ARG names, compose ${VAR}
references, .env.example with empty or placeholder values), e2e logs (one-time sign-in link values, `pass:`
test results), API documents that name settings and a plain-text problem list pass. A real literal secret
anywhere is still refused, and the refusal names the file and the line, never the value. Secret-looking
values are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import pytest

from orch import publish, secretscan
from orch.errors import Refused

LIT = "x9fK2" + "mQ7pL4vR8sT1wZ3"  # a random-looking literal
LAUNCH = "Zk3p9" + "QwX7aLmN2bVq8rT0uYw" + "Hc4dEf5g"  # a one-time sign-in token's shape (32, pagelaunch)

# app.toml: line 9 is only a comment that lists which access keys the app checks (FERN-24)
APP_TOML = """name = "fernscout-mini"
about = "Fernscout mini app"
stack = "docker"
health = "/health"
store = "sqlite"
reach = "public"
auth = true

# access keys: FERN_API_TOKEN, FERN_ADMIN_TOKEN (set them with orch publish env set)
# token: read from FERN_API_TOKEN at start
"""

DOCKERFILE = """FROM rust:1.82 AS build
ARG FERN_API_TOKEN
ARG ADMIN_PASSWORD=
WORKDIR /src
COPY . .
RUN cargo build --release
FROM debian:bookworm-slim
ENV FERN_API_TOKEN=${FERN_API_TOKEN}
ENV ADMIN_PASSWORD=$ADMIN_PASSWORD
ENV DB_PASSWORD_FILE=/run/secrets/db_password
# secret: given by the host, never baked in
CMD ["/app/fernscout"]
"""

COMPOSE = """services:
  app:
    build: .
    environment:
      FERN_API_TOKEN: ${FERN_API_TOKEN}
      FERN_ADMIN_TOKEN: "${FERN_ADMIN_TOKEN:?set FERN_ADMIN_TOKEN}"
      - SESSION_SECRET=${SESSION_SECRET:-}
    secrets:
      - db_password
secrets:
  db_password:
    file: ./secrets/db_password.txt
"""

ENV_EXAMPLE = """# copy to .env and fill in
FERN_API_TOKEN=
FERN_ADMIN_TOKEN=changeme
SESSION_SECRET=<your-session-secret>
DB_PASSWORD=your-db-password-here
API_KEY=xxxxxxxxxxxx
SMTP_PASSWORD=""
"""

RUST_SETTINGS = """/// Settings the app reads. The api_key: FERN_API_KEY; secret: FERN_ADMIN_TOKEN.
// token: checked in every request
/* password: never stored */
const TOKEN_VAR: &str = "FERN_API_TOKEN";
const SECRET_VARS: [&str; 2] = ["FERN_API_TOKEN", "FERN_ADMIN_TOKEN"];
const TOKEN_HEADER: &str = "X-Fern-Token";
pub struct Settings {
    pub api_token: String,
    admin_token: Option<String>,
}
fn load() -> Settings {
    let api_token = std::env::var(TOKEN_VAR).unwrap_or_default();
    Settings { api_token, admin_token: std::env::var("FERN_ADMIN_TOKEN").ok() }
}
"""


def _docker_app(tmp_path):
    app = tmp_path / "fernscout-mini"
    (app / "src").mkdir(parents=True)
    (app / "app.toml").write_text(APP_TOML)
    (app / "Dockerfile").write_text(DOCKERFILE)
    (app / "compose.yaml").write_text(COMPOSE)
    (app / "src" / "main.rs").write_text(RUST_SETTINGS)
    return app


def test_the_docker_app_folder_packs(proj, tmp_path):
    app = _docker_app(tmp_path)
    assert publish.pack(app, root=proj, name="fernscout-mini")
    # ORCH-4021: publish reads names only; the relay file door keeps the rule for the contents
    for p in sorted(q for q in app.rglob("*") if q.is_file()):
        secretscan.refuse_if_secret(p.read_bytes(), "file", proj, name=p.relative_to(app).as_posix())


def test_env_example_with_empty_and_placeholder_values_passes(proj):
    secretscan.refuse_if_secret(ENV_EXAMPLE.encode(), "file", proj, name=".env.example")


def test_the_app_toml_comment_was_refused_before():
    """The bug: the line rule read the comment's list of key names as a value."""
    line = APP_TOML.split("\n")[8]
    assert line.startswith("#") and secretscan.find(line, None, strict=False)
    assert not secretscan.find(line, None, strict=False, shape=True)


REAL = [
    ("app.toml", 'token = "hunter2"', 11),
    ("app.toml", "password = hunter2", 11),
    ("app.toml", "# password=hunter2", 11),  # a commented-out setting is a setting
    ("app.toml", f"# token: {LIT}", 11),  # a random-looking word in a comment
    ("app.toml", '# secret: "hunter2"', 11),  # a quoted text in a comment
    ("Dockerfile", f"ENV FERN_API_TOKEN={LIT}", 13),
    ("Dockerfile", "ENV ADMIN_PASSWORD=hunter2", 13),
    ("Dockerfile", "ARG ADMIN_PASSWORD=hunter2", 13),
    ("compose.yaml", "      FERN_API_TOKEN: hunter2", 13),
    ("compose.yaml", "      - SESSION_SECRET=${SESSION_SECRET:-hunter2}", 13),  # a default is a value
    ("compose.yaml", f'      FERN_ADMIN_TOKEN: "{LIT}"', 13),
    ("src/main.rs", f'const TOKEN: &str = "{LIT}";', 15),
    ("src/main.rs", 'let password = "hunter2";', 15),
    ("src/main.rs", f'// token = "{LIT}"', 15),
]


@pytest.mark.parametrize(("rel", "line", "n"), REAL, ids=[f"{r}:{i}" for i, (r, _, _) in enumerate(REAL)])
def test_a_real_literal_secret_in_the_docker_app_is_refused_with_file_and_line(proj, tmp_path, rel, line, n):
    app = _docker_app(tmp_path)
    f = app / rel
    f.write_text(f.read_text() + line + "\n")
    assert f.read_text().count("\n") == n
    with pytest.raises(Refused) as e:  # ORCH-4021: the relay file door, not publish, reads contents
        secretscan.refuse_if_secret(f.read_bytes(), "file", proj, name=rel)
    msg = str(e.value)
    assert f"on line {n}" in msg
    assert LIT not in msg and "hunter2" not in msg


@pytest.mark.parametrize(
    "line",
    ["FERN_ADMIN_TOKEN=hunter2", f"API_KEY={LIT}", 'SMTP_PASSWORD="hunter2"', "DB_PASSWORD=${X:-hunter2}"],
)
def test_a_real_value_in_env_example_is_refused(proj, line):
    data = (ENV_EXAMPLE + line + "\n").encode()
    with pytest.raises(Refused) as e:
        secretscan.refuse_if_secret(data, "file", proj, name=".env.example")
    assert "'.env.example'" in str(e.value) and "on line 8" in str(e.value)


# ORCH-2511 (b): evidence files, relay texts and ticket notes
E2E_LOG = f"""== e2e sign-in ==
open http://127.0.0.1:8765/#launch={LAUNCH}
launch_token={LAUNCH}
PASS: sign-in link opens the dashboard
PASS: test_signin_twice_is_refused
pass: 12
pass: 3/3 failed: 0
"""

API_DOC = """# Fern API

Every request carries the header `X-Fern-Token`.

| name | type | meaning |
|---|---|---|
| api_token | string | the token the app checks |

- `api_token`: string (required), sent as a header, never stored
- token_header: X-Fern-Token
- secret: FERN_ADMIN_TOKEN
token: string (required)
password: required
"""

PROBLEMS = """Problems found on 29 Nov
1. The token: refused when it has a dot in it
2. Password: shown in the log once (fixed)
3. api_key: read from FERN_API_KEY, never from the folder
"""


DOCS = [("e2e.log", E2E_LOG), ("api.md", API_DOC), ("problems.txt", PROBLEMS)]


@pytest.mark.parametrize(("name", "text"), DOCS)
def test_evidence_files_that_name_settings_pass(proj, run, new_ticket, name, text):
    tid = new_ticket("Fern sign-in check")
    run("check", "add", tid, "Run the e2e")
    (proj / name).write_text(text)
    code, out, err = run("check", "done", tid, "c1", "--file", name)
    assert code == 0, err


def test_a_secret_in_an_evidence_file_is_refused_with_file_and_line(proj, run, new_ticket):
    tid = new_ticket("Fern sign-in check")
    run("check", "add", tid, "Run the e2e")
    (proj / "e2e.log").write_text(E2E_LOG + "password: hunter2\n")
    code, out, err = run("check", "done", tid, "c1", "--file", "e2e.log")
    assert code != 0
    assert "'e2e.log'" in err and "on line 8" in err and "hunter2" not in err + out


@pytest.mark.parametrize("text", [E2E_LOG, API_DOC, PROBLEMS])
def test_relay_texts_and_ticket_notes_that_name_settings_pass(proj, text):
    secretscan.refuse_if_secret_in(proj, {"text": text}, "message")  # a relay send
    secretscan.refuse_if_secret_in(proj, {"note": text}, "ticket", verb="saved", strict=True)  # a ticket note


@pytest.mark.parametrize(
    "line", ["password: hunter2", f"API_TOKEN={LIT}", 'token = "hunter2"', "secret: ${S:-hunter2}"]
)
def test_a_secret_in_a_relay_text_or_note_is_refused_with_its_line(proj, line):
    with pytest.raises(Refused) as e:
        secretscan.refuse_if_secret_in(proj, {"note": PROBLEMS + line}, "ticket", verb="saved", strict=True)
    assert "in its note on line 5" in str(e.value) and "hunter2" not in str(e.value)
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(proj, {"text": line}, "message")


def test_long_lived_tokens_in_a_sign_in_link_are_still_refused():
    """Only the one-time token passes: a dashboard login token (odt_) keeps its pattern."""
    line = "sign-in link: http://h/#launch=odt_abcdefgh_" + LAUNCH * 2
    assert secretscan.find(line, None, strict=False, shape=True)


@pytest.mark.parametrize(
    "line",
    [
        "password=my_dog_rex",  # no placeholder: only `your-...` and `insert ... here`
        "password=$ecret123",  # `$NAME` is a reference only in the env-name shape
        "token=<s3cr3t99>",  # `<...>` is a placeholder only in letters
        "secret=[abc123]",
        "pass: 1234",  # a count is short; a PIN-like number is a value
        "pass: hunter2",
        "launch_token=hunter2",  # only a pagelaunch token's shape after launch_token
        "launch_password=" + LAUNCH,  # only after launch_token
        "password: password",
        "token: ${T:+hunter2}",  # an alternative value is a value
        "/* password: hunter2 */",  # a comment with a value in it
        "# token: hunter2",
        "password: correct horse battery staple",  # a passphrase of plain words
    ],
)
def test_the_exceptions_are_narrow(line):
    assert secretscan.find(line, None, strict=False, shape=True), line


# ORCH-2511 (29 Nov 14:58): a plain relay message that quoted Rust lines with a typed secret argument was
# refused ("has a password or secret value in its text"). Quoted program code in a text is read as the code
# file would be; a literal value in it is still one.
QUOTED_CODE = [
    "fn mac(secret: &[u8]) -> Vec<u8> {",
    "pub fn verify(token: &str, secret: &[u8]) -> bool",
    "fn login(password: SecretString, user: &str)",
    "    secret: &[u8],",
    "    token: Option<String>,",
    "    password: &'a mut Zeroizing<String>,",
    "    key_secret: [u8; 32],",
    "    token: auth::Token,",
    "    token: impl Into<String>",
    "the handler takes `secret: &[u8]` and `token: String`, nothing else",
    "let token = make_token(&s);",
    'let secret = std::env::var("APP_SECRET")?;',
    'token := os.Getenv("X_TOKEN")',
    "let password = args.password.clone();",
    "def check(token: str, secret: bytes) -> bool:",
    "function send(token: string, password?: string) {}",
]


@pytest.mark.parametrize("line", QUOTED_CODE)
def test_a_text_that_quotes_code_lines_passes(proj, line):
    text = f"In mac.rs the check is wrong:\n\n{line}\n\nCan you take a look?"
    secretscan.refuse_if_secret_in(proj, {"text": text}, "message")  # a relay send
    secretscan.refuse_if_secret_in(proj, {"note": text}, "ticket", verb="saved", strict=True)  # a ticket note
    # an evidence file
    secretscan.refuse_if_secret(text.encode(), "file", proj, verb="saved", name="review.md")


def test_a_fenced_code_block_in_a_text_is_read_as_code(proj):
    block = "self.token = token\nif token == expected {\n    let secret = cfg.secret;\n}"
    secretscan.refuse_if_secret_in(proj, {"text": f"Look:\n```rust\n{block}\n```\nthanks"}, "message")
    for text in (
        block,  # not in a fence
        f"```\n{block}\n```",  # a fence that names no language
        f"```sh\n{block}\n```",  # shell is no program code here: PASSWORD=x is a value
        f"```rust\n{block}",  # never closed
    ):
        with pytest.raises(Refused):
            secretscan.refuse_if_secret_in(proj, {"text": text}, "message")
    with pytest.raises(Refused) as e:  # a literal in the block is a value, and the refusal names its line
        secretscan.refuse_if_secret_in(
            proj, {"text": f'Look:\n```rust\n{block}\nlet token = "hunter2";\n```'}, "message"
        )
    assert "in its text on line 7" in str(e.value) and "hunter2" not in str(e.value)
    for line in ("password = hunter2", "PASSWORD: hunter2", "token = tok3n;"):  # stricter than a code file
        with pytest.raises(Refused):
            secretscan.refuse_if_secret_in(proj, {"text": f"```python\n{line}\n```"}, "message")


@pytest.mark.parametrize(
    "line",
    [
        'fn mac(secret: &str = "hunter2")',  # a literal in a function head
        f"fn mac(secret: {LIT})",  # a random-looking word
        'let token = make_token("' + LIT + '");',
        'let secret = std::env::var("APP_SECRET").unwrap_or("hunter2");',
        "password: &hunter2",  # only a type after &
        "password: &Welcome",
        "password: &mut hunter2",
        "password = Summer(2024)",  # a call only of a dotted, :: or snake_case name
        "password = summer(2024)",
        "token = my_dog(rex",  # brackets that never close
        "secret: [hunter2]",
        "password: Vec<u8>hunter2",  # a type ends at , ; ) { } = or the line's end
        "password: Option<String> hunter2",
        "password: a.b",
        "def login(password: hunter2)",  # a bare word with a digit is a value, also in a function head
        "def login(user, password: hunter2 = None)",
        "fn f(a: u8) and then password: Welcome",  # a parameter starts after ( or ,
        "fn f(token: `hunter2`)",  # a backtick string is a literal
        "token: `hunter2`",
        "token = make_token(&s) hunter2",  # only code after a call
        "token = a.b(c) + hunter2",
        "the function (password: hunter2)",  # no named function
        "undefined (password: hunter2)",  # `def` only as a word
    ],
)
def test_quoted_code_exceptions_are_narrow(line):
    assert secretscan.find(line, None, strict=False, shape=True), line
