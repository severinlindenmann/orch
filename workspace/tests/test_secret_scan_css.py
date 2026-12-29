"""ORCH-3452: the publish secret check refused the master style sheets (components.css, widgets.css) as a
secret value: CSS selectors such as `.session-state[data-state=signed-in]`, `[data-key=device-link]` or
`.session-dock-b:focus{outline:none}` read as `name: value` under the text rule. A style sheet is now read
like a page's scripts: each selector with the code rule (a secret name counts only with a literal), every
declaration and comment with the full text rule. A planted secret in a style sheet is still refused.
Secret-looking values are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

from pathlib import Path

import pytest

from orch import publish, secretscan
from orch.errors import Refused

STATIC = Path(__file__).resolve().parents[1] / "src" / "orch_ui" / "static"
LIT = "x9fK2" + "mQ7pL4vR8sT1wZ3"  # a random-looking literal
APP_TOML = 'name = "styled"\nstack = "static"\npublic = false\n'


def _app(tmp_path, css: dict[str, str]):
    app = tmp_path / "styled"
    app.mkdir()
    (app / "app.toml").write_text(APP_TOML)
    (app / "index.html").write_text('<link rel="stylesheet" href="components.css">\n<p>Hi</p>\n')
    for name, text in css.items():
        (app / name).write_text(text, encoding="utf-8")
    return app


def test_the_master_style_sheets_pack(proj, tmp_path):
    sheets = {p.name: p.read_text(encoding="utf-8") for p in sorted(STATIC.glob("*.css"))}
    assert {"components.css", "widgets.css"} <= set(sheets)
    assert publish.pack(_app(tmp_path, sheets), root=proj, name="styled")


def test_the_flagged_rules_were_refused_by_the_text_rule():
    """The bug: these lines of the master CSS are refused when a style sheet is read as plain text."""
    line = ".session-dock-b:focus{outline:none}"
    assert secretscan.find(line, None, strict=False, shape=True)
    assert not secretscan.find(line, None, strict=False, shape=True, style=True)


def test_the_name_of_an_element_passes_as_text_too():
    """`data-key` with a plain name is no secret in any text since ORCH-5094, not only in a style sheet."""
    for line in (
        '.live-ph .key,.live-ctl [data-key="live-full"]{display:none}',
        ".settings [data-key=device-link]{order:-3}",
    ):
        assert not secretscan.find(line, None, strict=False, shape=True)
        assert not secretscan.find(line, None, strict=False, shape=True, style=True)


PLANTED = [
    ".auth { --api-token: hunter2; }",
    ".auth{--api-token:hunter2}",
    "$api-token: hunter2;",
    "@api-token: hunter2;",
    ":root{\n  --api-token: hunter2\n  .nested{color:red}\n}",
    ":root{\n  --api-token:hunter2\n  .nested{color:red}\n}",
    ".a{\n  token:hunter2\n  .nested{color:red}\n}",
    "$api-token:hunter2\n.a{color:red}",
    "/* password: hunter2 */ .a{color:red}",
    "// password: hunter2\n.a{color:red}",
    f".a[data-token='{LIT}']{{color:red}}",
    f':root{{--api-token:"{LIT}"}}',
    f":root{{--secret-key:{LIT}}}",
    f".x{{background:url('https://example.test/i.png?token={LIT}')}}",
    f"/* password: '{LIT}' */",
    "/* key */ .y{content:'" + "ghp_" + "A1b2C3d4E5" * 3 + "'}",
    ".z{--k:'" + "sk_live_" + "A1b2C3d4" * 3 + "'}",
    "/* " + "AKIA" + "ABCDEFGH12345678" + " */",
]


@pytest.mark.parametrize("name", ["site.css", "theme.scss", "theme.sass", "theme.less"])
@pytest.mark.parametrize("line", PLANTED, ids=[str(i) for i in range(len(PLANTED))])
def test_a_planted_secret_in_a_style_sheet_is_still_refused(proj, name, line):
    master = (STATIC / "components.css").read_text(encoding="utf-8")
    data = (master + "\n" + line + "\n").encode()
    with pytest.raises(Refused) as e:  # ORCH-4021: publish no longer reads contents; the relay file door does
        secretscan.refuse_if_secret(data, "file", proj, name=name)
    assert LIT not in str(e.value)


def test_a_relay_file_send_reads_a_style_sheet_by_its_name(proj):
    data = (STATIC / "widgets.css").read_bytes()
    secretscan.refuse_if_secret(data, "file", proj, name="widgets.css")  # passes
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(
            data + f'\n:root{{--token:"{LIT}"}}\n'.encode(), "file", proj, name="w.css"
        )


def test_a_url_in_a_declaration_is_no_comment():
    """`url(https://...)` keeps its `//`; the selector after it is still split off."""
    text = ".a{background:url(https://example.test/a.png)} .session-dock-b:focus{outline:none}"
    assert not secretscan.find(text, None, strict=False, shape=True, style=True)


def test_scss_interpolation_is_no_rule():
    text = ".icon-#{$name}:focus{outline:none}\n.session-dock-b:focus{outline:none}"
    assert not secretscan.find(text, None, strict=False, shape=True, style=True)
    assert secretscan.find(text + "\n$api-token: hunter2;", None, strict=False, shape=True, style=True)
    for bad in (
        ".x#{$token:hunter2}{color:red}",
        ".x#{ ; } token:hunter2 .a{color:red}",
        ".x#{\ntoken:hunter2\n.a{}",
    ):
        assert secretscan.find(bad, None, strict=False, shape=True, style=True), bad


def test_selectors_only_in_the_first_window(proj):
    """A later window of a big sheet may start inside a comment: it keeps the text rule (fail closed)."""
    line = ".session-dock-b:focus{outline:none}\n"
    big = ("/* " + "x" * 80 + " */\n") * (secretscan.MAX_BYTES // 80) + line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(big.encode(), "file", proj, name="big.css")


@pytest.mark.parametrize("name", ["a.css", "B.CSS", "x/theme.scss", "t.less"])
def test_style_sheets(name):
    assert secretscan.is_style(name) and not secretscan.is_code(name)


@pytest.mark.parametrize("name", [None, "", "a.sass", "a.css.txt", "a.html", "a.js"])
def test_not_style_sheets(name):
    assert not secretscan.is_style(name)
