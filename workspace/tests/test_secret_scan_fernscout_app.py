"""ORCH-2573 (Fernscout FERN-12): their public travel app (tests/fixtures/fsmini, MIT) is published
whole with `orch publish app`, and every folder of it passes the publish scan: Rust with cookie names and test
fixtures, JavaScript with key checks, a sign-in step and a storage name, CSS selectors, minified Leaflet, an
SMTP example in a comment, a test script and the Mini GPS sources. A real literal secret written into any of
those files is still refused, and the refusal names the file and the line, never the value. Secret-looking
values are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from orch import publish, secretscan

APP = Path(__file__).parent / "fixtures" / "fsmini"
LIT = "x9fK2" + "mQ7pL4vR8sT1wZ3"  # a random-looking literal


def _hits(proj, rel: str, text: str) -> list[dict]:
    """The scanner with every file-kind rule the old publish content scan set (ORCH-4021: publish no longer
    reads contents, so the rules are kept covered by calling the one scanner directly)."""
    return secretscan.find(
        text,
        proj,
        strict=False,
        shape=True,
        code=secretscan.is_code(rel),
        test=secretscan.is_test(rel),
        markup=secretscan.is_markup(rel),
        style=secretscan.is_style(rel),
    )


@pytest.mark.parametrize("folder", [".", "server", "web", "demo-content", "ios"])
def test_every_folder_of_the_app_passes(proj, folder):
    # packed from a copy: the checkout may itself sit in a hidden folder, which orch never shares (the local check)
    app = proj / "fsmini"
    shutil.copytree(APP, app)
    assert publish.pack(app / folder, root=proj, name="travel")
    for p in sorted(q for q in (APP / folder).rglob("*") if q.is_file()):
        rel = p.relative_to(APP).as_posix()
        assert not _hits(proj, rel, p.read_text("utf-8", "replace")), rel


def test_the_fixture_is_the_app_as_it_is():
    """The lines Fernscout reported are in the fixture: the test proves the scan, not an edited copy."""
    text = {
        p.relative_to(APP).as_posix(): p.read_text("utf-8", "replace")
        for p in APP.rglob("*.*")
        if p.is_file()
    }
    for rel, piece in [
        ("server/src/auth.rs", 'strip_prefix("mini_session=")'),
        ("server/src/mail.rs", "smtps://user:pass@host:465"),
        ("server/src/teaser.rs", "credentials:'same-origin'"),
        ("server/src/tests.rs", 'secret: Some("test-secret".into())'),
        ("web/app.js", "e.key === 'ArrowRight'"),
        ("web/app.js", "let authStep = 'start'"),
        ("web/app.js", "const KEY = 'fernscout-mini';"),
        ("web/map.css", ".pin.merged::after"),
        ("web/lib/leaflet.js", "closeOnEscapeKey:!0"),
        ("server/e2e-example.sh", "MINI_SECRET=e2e-secret"),
    ]:
        assert piece in text[rel], (rel, piece)


def _copy(tmp_path) -> Path:
    app = tmp_path / "travel"
    shutil.copytree(APP, app)
    return app


LITERALS = [
    ("web/app.js", "const token = 'hunter2';"),
    ("web/app.js", f"const KEY = '{LIT}';"),
    ("web/app.js", "let authStep = process.env.STEP || 'hunter2';"),
    ("web/app.js", "if (e.key === 'ArrowRight') { const apiToken = \"abc123\"; }"),
    ("web/app.js", 'a={x:1},b={password:"hunter2"},c=2'),
    ("web/app.js", "const password = 'correct horse battery staple';"),
    ("web/api.js", "fetch(u, { credentials: 'abc123def' });"),
    ("web/map.css", '.pin{--api-token: "hunter2"}'),
    ("server/src/main.rs", 'let password = "hunter";'),
    ("server/src/auth.rs", f'let c = "mini_session={LIT}";'),
    ("server/src/auth.rs", 'let url = "smtp://mail.example.org/?password=hunter2";'),
    ("server/src/media.rs", f'let key = util::sha_hex(b"x"); let secret = "{LIT}";'),
    ("server/src/tests.rs", 'let s = Settings { secret: Some("hunter-two".into()), ..Settings::default() };'),
    (
        "server/src/tests.rs",
        f'assert_eq!(t.post("/api/auth/link", &[], json!({{"token": "{LIT}"}})).await.status, 401);',
    ),
    ("server/src/mail.rs", "// smtps://bob:hunter2@mail.example.org:465"),
    ("server/e2e-example.sh", "MINI_SECRET=hunter2"),
    ("ios/MiniGPS/Setup.swift", 'let token = "hunter2"'),
    # outside review (ORCH-2573): each of these passed a first draft of the change
    ("web/app.js", f'if (apiToken === "{LIT}") grantAccess();'),
    ("web/app.js", f'const token = /* , */ "{LIT}";'),
    ("web/app.js", 'const apiKey = "orch-production";'),
    ("web/app.js", 'const token = "correct horse battery staple";'),
    ("web/app.js", "const env = \"API_TOKEN='hunter2'\";"),
    ("web/map.css", ".auth { --api-token: hunter2; }"),
    ("server/run-local.sh", "psql 'postgres://app:password@db.internal/prod'"),
    ("server/src/tests.rs", 'let password = "sun";'),
]


@pytest.mark.parametrize(("rel", "line"), LITERALS, ids=[f"{r}:{i}" for i, (r, _) in enumerate(LITERALS)])
def test_a_real_literal_in_the_app_is_still_refused(proj, tmp_path, rel, line):
    app = _copy(tmp_path)
    f = app / rel
    before = f.read_text("utf-8")
    sep = "" if before.endswith("\n") else "\n"
    f.write_text(before + sep + line + "\n", "utf-8")
    hits = _hits(proj, rel, f.read_text("utf-8"))
    assert (before + sep).count(chr(10)) + 1 in {h["line"] for h in hits}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("server/src/tests.rs", True),
        ("tests/test_api.py", True),
        ("pkg/api_test.go", True),
        ("web/app.test.js", True),
        ("server/e2e-example.sh", True),
        ("ios/MiniGPSTests/MiniGPSTests.swift", True),
        ("scripts/local-test.sh", False),
        ("server/src/main.rs", False),
        ("web/contest.js", False),
        ("src/latest.rs", False),
    ],
)
def test_test_files_by_path(name, expected):
    assert secretscan.is_test(name) is expected


@pytest.mark.parametrize(
    "line",
    [
        "if (e.key === 'ArrowRight') go(1);",
        "const KEY = 'fernscout-mini-r2';",
        "r = await fetch(path, { credentials: 'same-origin' });",
        'defaults.set(e, forKey: "lastError")',
        'let t = Text { session: "Sevi".into(), translated: false };',
        'sig_cell = cell("28px 32px 28px"),',
        'window.Icon={paths:{"map-pin": "<path d=\\"M20 10c0 4.993-5.539 10.193\\" />"}};',
    ],
)
def test_plain_words_and_code_in_a_code_file_pass(line):
    assert secretscan.find(line, None, strict=False, code=True, shape=True) == []


@pytest.mark.parametrize(
    "line",
    [
        'let secret = "test-secret";',  # a test value outside a test file: after a password word it counts
        'let pin = "1234";',
        "const token = 'abc123';",
        f'const token = "{LIT[:8]}.{LIT[8:]}";',  # a random run with a dot in it
    ],
)
def test_password_words_and_token_shapes_still_count_outside_tests(line):
    assert secretscan.find(line, None, strict=False, code=True, shape=True)


def test_only_a_pseudo_element_after_two_colons_is_no_value():
    assert secretscan.find(".pin::after{content:none}", None, strict=False, shape=True) == []
    assert secretscan.find("token::hunter2", None, strict=False, shape=True)


def test_a_test_value_passes_only_in_a_test_file():
    line = 'let s = Settings { secret: Some("test-secret".into()) };'
    assert secretscan.find(line, None, strict=False, code=True, shape=True, test=True) == []
    assert secretscan.find(line, None, strict=False, code=True, shape=True)
    assert secretscan.find("ADMIN_PASSWORD=gps-test", None, strict=False, shape=True, test=False)


def test_a_placeholder_password_in_a_web_address_is_none():
    assert secretscan.find("// smtps://user:pass@host:465", None, strict=False, code=True, shape=True) == []
    assert secretscan.find("url = postgres://app:${DB_PASSWORD}@db/x", None, strict=False, shape=True) == []
    assert secretscan.find("url = postgres://app:hunter2@db/x", None, strict=False, shape=True)
    # the phone view and other strict scans keep the plain pattern
    assert secretscan.find("// smtps://user:pass@host:465", None, strict=False)


# ORCH-2597 (security review of #3598): a comparison is no value only after a weak name (a pressed key, a
# sign-in step); a password or token name compared with a human-chosen literal is a hard-coded secret
@pytest.mark.parametrize(
    "line",
    [
        'if password == "Sommer2024!": ok()',
        "if (password === 'Winter2025') login();",
        'if token == "blue-horse": allow()',
        'if admin_password == "Hunter2024!":',
        "if (apiToken === 'orch-production') allow();",
    ],
)
def test_a_password_or_token_compared_with_a_literal_counts(line):
    assert secretscan.find(line, None, strict=False, code=True, shape=True)


@pytest.mark.parametrize(
    "line",
    [
        "if (e.key === 'ArrowRight') go(1);",
        "if (authStep === 'code') show();",
        "if (token === '') return;",
        "if (password === confirmPassword) ok();",
        "if (token == null) return",
        'if token == "": return',
    ],
)
def test_a_comparison_after_a_weak_name_or_with_no_value_passes(line):
    assert secretscan.find(line, None, strict=False, code=True, shape=True) == []
