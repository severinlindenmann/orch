"""R6.2 style lint: the repo is clean against the allowlist, and planted violations are caught."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import check_style as cs  # noqa: E402


def test_repo_matches_allowlist():
    import json

    assert cs.violations(cs.scan(), json.loads(cs.ALLOWLIST.read_text())) == []


def test_count_hex_and_style():
    assert cs.count("a{color:#fff;background:#12ab34}") == {"hex": 2, "style": 0}
    assert cs.count("<style>x</style><STYLE>") == {"hex": 0, "style": 2}


def test_scan_includes_tracked_non_ascii_paths(tmp_path):
    name = "caf\u00e9 page.html"
    (tmp_path / name).write_text("<style>x</style>", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", name], check=True)
    assert cs.scan(tmp_path) == {name: {"hex": 0, "style": 1}}


def test_false_positives_not_counted():
    assert cs.count('href="#main" &#123; url(a#b) #abcde x#fff') == {"hex": 0, "style": 0}


def test_issue_refs_in_comments_not_counted():
    assert cs.count("// flake (#825)\n/* #795 A1 */ <!-- #123 -->") == {"hex": 0, "style": 0}
    assert cs.count("a{color:#fff} // was #000\nlet u = 'https://x/#abc'; c = '#123'") == {"hex": 2, "style": 0}


def test_href_anchor_is_not_a_colour():
    assert cs.count('<a href="#add">x</a> el("a",{href:\'#add\'}) a{color:#add}') == {"hex": 1, "style": 0}


def test_generated_data_samples_and_tests_are_exempt():
    files = cs.scan()
    assert not any(f.endswith("look-data.js") or "/templates/" in f or "/tests/" in f for f in files)


def test_more_hex_fails_fewer_passes():
    allowed = {"a.html": {"hex": 2, "style": 0}}
    assert cs.violations({"a.html": {"hex": 3, "style": 0}}, allowed)
    assert not cs.violations({"a.html": {"hex": 2, "style": 0}}, allowed)
    assert not cs.violations({"a.html": {"hex": 1, "style": 0}}, allowed)


def test_new_file_and_new_css_fail():
    assert cs.violations({"new.js": {"hex": 1, "style": 0}}, {})
    assert cs.violations({"new.css": {"hex": 0, "style": 0}}, {})


def test_master_is_exempt():
    assert not any(f.startswith(cs.EXEMPT_PREFIX) for f in cs.scan())


def test_focus_ring_is_never_an_outline_colour():
    """--focus-ring is a box-shadow list: inside `outline` the whole rule is dropped and focus is invisible."""
    import re

    files = subprocess.run(["git", "-C", str(cs.ROOT), "ls-files", "*.css"], capture_output=True, text=True, check=True)
    bad = [
        f
        for f in files.stdout.splitlines()
        if re.search(r"outline[a-z-]*\s*:[^;{}]*var\(--focus-ring\)", (cs.ROOT / f).read_text(encoding="utf-8"))
    ]
    assert bad == []
