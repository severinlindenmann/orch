"""ORCH-2499: the file scan (publish, relay file sends) reads program code. Typical sign-in code (typed
arguments, struct fields, env lookups, function-call assignments) in Rust, Python and TypeScript must pack;
a secret name with a literal value (a quoted text, or a long bare word with letters and digits) must still be
refused, and so must every token pattern and every file that is not code. The phone view's hiding is as
generous as before. Secret-looking values are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import time

import pytest

from orch import phone_view, publish, secretscan
from orch.errors import Refused

LIT = "x9fK2" + "mQ7pL4vR8sT1wZ3"  # a random-looking literal

RUST_MAIN = """use std::env;

/// The token is read from the env at start.
pub struct State {
    pub sync_token: String,
    gps_token: Option<String>,
    pub secret_key: [u8; 32],
    session: Option<&'static str>,
}

pub fn mac(secret: &[u8], msg: &[u8]) -> String {
    let mac = hmac(secret, msg);
    hex(&mac)
}

fn main() {
    let secret = std::env::var("APP_SECRET").expect("APP_SECRET");
    let token = make_token(&state.secret);
    let tok = headers.get("x-token").and_then(|v| v.to_str().ok());
    let auth_token: String = env::var("AUTH_TOKEN").unwrap_or_default();
    let state = State { sync_token: token.clone(), gps_token: None, secret_key: key, session: None };
    let password = read_password()?;
    let api_key = cfg.api_key.as_deref();
    let token = env!("BUILD_TOKEN");
    check(token == expected_token);
}
"""

PYTHON_AUTH = """import os
from typing import Optional


class Session:
    token: str
    refresh_token: Optional[str] = None
    secret: bytes


def check(token: str) -> bool:
    secret = os.environ["APP_SECRET"]
    password = getpass.getpass()
    api_key = settings.API_KEY
    auth_header = request.headers.get("Authorization")
    token = make_token(secret, user_id)
    return hmac.compare_digest(token, expected)


def login(user: str, password: str, *, otp_token: Optional[str] = None) -> Session:
    return Session(token=token, secret=secret)
"""

TS_AUTH = """export interface Auth {
  token: string;
  refreshToken?: string;
  secret: Uint8Array;
}

export function verify(token: string): boolean {
  const secret = process.env.APP_SECRET ?? "";
  const authToken = req.headers["x-auth-token"];
  const password = await readPassword();
  const apiKey = config.apiKey;
  return timingSafeEqual(mac(secret, token), expected);
}

export const session = { token: token, secret: secret };
"""

APP_TOML = 'name = "fern-mini"\nstack = "static"\npublic = false\n'
README = "# Fern mini\n\nLogs in with the shared secret from the environment.\n"


def _app(tmp_path):
    app = tmp_path / "fern-mini"
    (app / "src").mkdir(parents=True)
    (app / "app.toml").write_text(APP_TOML)
    (app / "README.md").write_text(README)
    (app / "src" / "main.rs").write_text(RUST_MAIN)
    (app / "auth.py").write_text(PYTHON_AUTH)
    (app / "web").mkdir()
    (app / "web" / "auth.ts").write_text(TS_AUTH)
    return app


def test_the_fixture_app_with_sign_in_code_packs(proj, tmp_path):
    data = publish.pack(_app(tmp_path), root=proj, name="fern-mini")
    assert data  # nothing refused


def test_the_same_code_was_refused_without_code_mode():
    """The bug: the phone view's line rule (kept for every file that is not code) flags these lines."""
    for text in (RUST_MAIN, PYTHON_AUTH, TS_AUTH):
        assert secretscan.find(text, None, strict=False)
        assert not secretscan.find(text, None, strict=False, code=True)


LITERALS = [
    ("src/main.rs", f'    let token = "{LIT}";'),
    ("src/main.rs", f'const SECRET: &str = "{LIT}";'),
    ("src/main.rs", 'let password = "hunter2";'),
    ("src/main.rs", f'let secret = b"{LIT}";'),
    ("src/main.rs", f'let secret = r#"{LIT}"#;'),
    ("src/main.rs", f"    let token = {LIT};"),
    ("src/main.rs", f'pub fn mac(secret: &[u8], token: "{LIT}") {{'),
    ("auth.py", f'API_TOKEN = "{LIT}"'),
    ("auth.py", "password = 'hunter2'"),
    ("auth.py", f'def check(token: str = "{LIT}") -> bool:'),
    ("auth.py", f'creds = {{"secret": "{LIT}"}}'),
    ("auth.py", f'token = """{LIT}"""'),
    ("web/auth.ts", f"const config = {{ token: '{LIT}' }};"),
    ("web/auth.ts", f"const apiKey = `{LIT}`;"),
    ("web/auth.ts", f'  "client_secret":"{LIT}",'),
    ("web/auth.ts", f"const tokens = {{ token: ['{LIT}'] }};"),
    # a literal inside a wrapper call, as a fallback, or random-looking anywhere in the value
    ("src/main.rs", 'let token = String::from("hunter2");'),
    ("src/main.rs", 'let secret = SecretString::new("hunter2".into());'),
    ("src/main.rs", 'pub token: Some("hunter2"),'),
    ("src/main.rs", 'let token = env::var("T").unwrap_or("hunter2".into());'),
    ("src/main.rs", f'let secret = Key::derive(&cfg, "{LIT}");'),
    ("auth.py", 'token = os.getenv("TOKEN") or "hunter2"'),
    ("auth.py", f'secret = os.getenv("APP_SECRET", "{LIT}")'),
    ("auth.py", 'password = "" + "hunter2"'),
    ("web/auth.ts", 'const secret = process.env.APP_SECRET ?? "hunter2";'),
    ("web/auth.ts", "const token = process.env.T || 'hunter2';"),
    # the value on the next line (rustfmt, black, prettier)
    ("src/main.rs", f'    let token =\n        "{LIT}";'),
    ("auth.py", 'password = (\n    "hunter2"\n)'),
    ("web/auth.ts", "const apiToken =\n  'hunter2';"),
]


@pytest.mark.parametrize(("rel", "line"), LITERALS, ids=[f"{r}:{i}" for i, (r, _) in enumerate(LITERALS)])
def test_a_literal_secret_in_code_is_still_refused(proj, tmp_path, rel, line):
    app = _app(tmp_path)
    f = app / rel
    f.write_text(f.read_text() + line + "\n")
    with pytest.raises(Refused) as e:
        publish.pack(app, root=proj, name="fern-mini")
    assert rel.split("/")[-1] in str(e.value) and "secret value" in str(e.value)
    assert LIT not in str(e.value) and "hunter2" not in str(e.value)


def test_token_patterns_stay_in_code_files(proj, tmp_path):
    for value in ("sk_live_" + "A1b2C3d4" * 3, "ghp_" + "A1b2C3d4E5" * 3, "AKIA" + "ABCDEFGH12345678"):
        app = tmp_path / value[:4]
        app.mkdir()
        (app / "app.toml").write_text(APP_TOML)
        (app / "main.rs").write_text(f'let client = Client::new("{value}");\n')  # no secret name at all
        with pytest.raises(Refused):
            publish.pack(app, root=proj, name="fern-mini")


@pytest.mark.parametrize("rel", ["app.toml", "README.md", "config.yaml", "settings.json", "run.sh", "notes"])
def test_files_that_are_not_code_keep_the_full_rule(proj, tmp_path, rel):
    """Config, Markdown, shell and files without a known code suffix: a bare value is a value."""
    app = _app(tmp_path)
    f = app / rel
    f.write_text((f.read_text() if f.exists() else "") + "\npassword = hunter\n")
    with pytest.raises(Refused):
        publish.pack(app, root=proj, name="fern-mini")


def test_relay_file_send_reads_code_by_its_name(proj):
    data = RUST_MAIN.encode()
    secretscan.refuse_if_secret(data, "file", proj, name="main.rs")  # passes
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(data, "file", proj)  # no name: the full rule
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(data, "file", proj, name="main.txt")
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(
            (RUST_MAIN + f'let token = "{LIT}";\n').encode(), "file", proj, name="main.rs"
        )


def test_a_code_file_inside_a_zip_keeps_the_full_rule(proj):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("main.rs", RUST_MAIN)
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(buf.getvalue(), "file", proj, name="src.zip")


def test_the_phone_view_still_hides_typed_names():
    for line in ("pub sync_token: String,", "def check(token: str) -> bool:", "let token = make_token(&s);"):
        assert phone_view._scrub_text(line) != line


def test_a_line_with_many_secret_names_is_fast_and_fails_closed():
    line = "f(" + ", ".join(f"token{i}: T" for i in range(5000)) + ")"
    t = time.monotonic()
    assert secretscan.find(line, None, strict=False, code=True)  # past the cap: counts as a hit
    assert time.monotonic() - t < 2
    assert not secretscan.find("f(" + ", ".join(f"token{i}: T" for i in range(10)) + ")", None, code=True)


@pytest.mark.parametrize("name", ["a.rs", "src/b.py", "C.TS", "dir with space/ü.tsx", "x.go"])
def test_is_code(name):
    assert secretscan.is_code(name)


@pytest.mark.parametrize("name", [None, "", "a.toml", ".env", "a.md", "a.sh", "Makefile", "a.rs.txt"])
def test_is_not_code(name):
    assert not secretscan.is_code(name)
