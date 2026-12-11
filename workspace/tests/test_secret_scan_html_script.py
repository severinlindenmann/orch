"""ORCH-3206: ordinary page script inside a web page passes the secret check as the same code in a .js file.

Report r-1205-2314-t_wbwbz6-2: `if (e.key === 'Escape') close();` passed in app.js but was refused inside a
<script> of index.html (read as text, `key` a secret name) and in a ticket note that quoted it in backticks.
"""

from __future__ import annotations

import pytest

from orch import publish, secretscan
from orch.errors import Refused

ESC = "if (e.key === 'Escape') close();"
ESC_DOUBLE = "if (event.key == 'Escape') hide();"
HANDLER = "document.addEventListener('keydown', (e) => { if (e.key === 'Escape') dlg.close() })"


def _page(body: str, open_tag: str = "<script>") -> bytes:
    return f"<!DOCTYPE html>\n<html><body>\n{open_tag}\n{body}\n</script>\n</body></html>\n".encode()


def _passes(data: bytes, name: str) -> bool:
    try:
        secretscan.refuse_if_secret(data, name=name)
    except Refused:
        return False
    return True


@pytest.mark.parametrize("line", [ESC, ESC_DOUBLE, HANDLER, "const k = `${e.key}`; if (k === 'Enter') go();"])
def test_page_script_gets_the_verdict_of_a_js_file(line):
    assert _passes(f"{line}\n".encode(), "app.js")
    assert _passes(_page(line), "index.html")
    assert _passes(_page(line), "page.htm")


@pytest.mark.parametrize(
    "tag", ['<script type="module">', "<script type='text/javascript'>", "<SCRIPT defer>"]
)
def test_javascript_script_types_are_code(tag):
    assert _passes(_page(ESC, tag), "index.html")


def test_script_on_one_line_with_its_tags():
    assert _passes(f"<p>Hi</p><script>{ESC}</script><p>end</p>\n".encode(), "index.html")


@pytest.mark.parametrize(
    "line",
    [
        'const password = "hunter2";',
        "const token = 'a8F3kq92LmZ0pX7vT4bN6cR1';",
        "const password =\n  'hunter2';",
    ],
)
def test_a_real_value_in_page_script_stays_refused(line):
    assert not _passes(f"{line}\n".encode(), "app.js")
    assert not _passes(_page(line), "index.html")


def test_the_rest_of_the_page_keeps_the_text_rule():
    page = f"<script>\n{ESC}\n</script>\n<!-- password: hunter2 -->\n".encode()
    with pytest.raises(Refused, match="line 4"):
        secretscan.refuse_if_secret(page, name="index.html")


def test_a_script_that_is_no_javascript_keeps_the_text_rule():
    data = _page('{"password": "hunter2"}', '<script type="application/ld+json">')
    assert not _passes(data, "index.html")


def test_a_script_with_src_keeps_the_text_rule():
    assert not _passes(_page("password: hunter2", '<script src="app.js">'), "index.html")


def test_script_parts_cut_a_line_at_its_tags():
    parts = secretscan.script_parts(["<p>a</p><script>x()</script><b>", "plain"])
    assert parts == {1: [("<p>a</p><script>", False), ("x()", True), ("</script><b>", False)]}


def test_an_unclosed_script_is_not_code():
    assert secretscan.script_parts(["<script>", "x()"]) == {}


def test_publish_reads_page_script_as_code():
    publish.scan_files(None, [("index.html", _page(HANDLER)), ("app.js", f"{HANDLER}\n".encode())])
    with pytest.raises(Refused, match="index.html"):
        publish.scan_files(None, [("index.html", _page('const password = "hunter2";'))])


@pytest.mark.parametrize(
    "text",
    [
        f"Moved `{ESC}` to static/app.js",
        f"```js\n{ESC_DOUBLE}\n```",
        f"The page closes on `{HANDLER}`.",
    ],
)
def test_a_note_quoting_a_comparison_passes(text):
    assert secretscan.find(text, shape=True) == []


@pytest.mark.parametrize(
    "text",
    [
        'check `password == "hunter2"` here',
        "token === 's3cr3tvalue99'",
        "secret == letmein",
        "key == a8F3kq92LmZ0pX7vT4bN6cR1",
        "password: hunter2",
    ],
)
def test_a_note_with_a_value_stays_refused(text):
    assert secretscan.find(text, shape=True) != []


@pytest.mark.parametrize(
    "page",
    [
        "<!-- <script>\npassword: hunter2\n</script> -->\n",
        "<textarea><script>\npassword: hunter2\n</script></textarea>\n",
        '<div title="<script>">\npassword: hunter2\n</script></div>\n',
    ],
)
def test_a_script_tag_that_is_no_script_element_keeps_the_text_rule(page):
    """Codex review: `<script` in a comment, a raw text element or an attribute starts no script."""
    assert not _passes(page.encode(), "index.html")


def test_a_value_on_the_next_line_after_a_tag_line_stays_refused():
    """Codex review: the opening tag on the label's line does not hide the value on the next one."""
    page = '<script>const password = (\n  "hunter2");\n</script>\n'
    assert not _passes(page.encode(), "index.html")


@pytest.mark.parametrize("text", ['key == "hunter2"', 'api_key == "sunshine"'])
def test_a_comparison_in_prose_keeps_the_text_rule(text):
    """Codex review: only quoted code (backticks, a fenced block) gets the comparison rule."""
    assert secretscan.find(text, shape=True) != []


@pytest.mark.parametrize(
    "page",
    [
        # a close tag with something after its name ends the script, as in a browser
        "<script>x()</script x>\npassword: hunter2\n<script>y()</script>\n",
        # a type inside another attribute's value is no type: this script is a template, its text no code
        '<script data-x="type=module" type="text/template">\npassword: hunter2\n</script>\n',
        # a second type: ambiguous, the text rule stays
        '<script type="module" type="text/template">\npassword: hunter2\n</script>\n',
    ],
)
def test_script_tags_are_read_as_a_browser_reads_them(page):
    """Security review: the close tag and the attributes are parsed, not searched."""
    assert not _passes(page.encode(), "index.html")


@pytest.mark.parametrize(
    "text",
    [
        '`key == "hunter2"`',
        "`if (key === 'a8F3kq92')`",
        "`key` == 'Escape-word9'",
        "key == 'Escape'` later `",
    ],
)
def test_the_note_comparison_rule_needs_one_code_span_and_a_plain_word(text):
    """Security review: digits or a literal outside one inline code span keep the text rule."""
    assert secretscan.find(text, shape=True) != []


def test_a_later_publish_chunk_keeps_the_text_rule(monkeypatch):
    """Security review: a later chunk may start inside a comment; only the first chunk reads scripts."""
    monkeypatch.setattr(secretscan, "MAX_BYTES", 140_002)  # the smallest window _scan_bytes allows
    page = "<!-- " + "x" * 200_000 + "\n<script>\npassword: hunter2\n</script> -->\n"
    with pytest.raises(Refused):
        publish.scan_files(None, [("index.html", page.encode())])
