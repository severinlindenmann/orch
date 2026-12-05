"""Actions in CI are fixed to a full commit where a moved tag could do harm (ORCH-3113).

- The release workflows build the relay and publish programs whose SHA-256 servers trust: every action there is
  fixed to a commit, with the version in a comment, and no build cache is restored into the build.
- A workflow that gives any job a write permission uses no outside action by tag or branch.
Plain text over the block style of our workflow files, like check_ci_timeouts.py.
"""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
RELEASES = ("relay-release.yml", "publish-release.yml")
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)(?:\s+#\s*(\S.*))?$")
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
WRITE = re.compile(r"^\s+[a-z-]+:\s*write\b|^permissions:\s*write-all", re.MULTILINE)


def uses(text: str) -> list[tuple[str, str]]:
    """(action, comment) for every `uses:` line; actions and workflows of this repo (./...) are left out."""
    found = [USES.match(line) for line in text.splitlines()]
    return [
        (m.group(1), m.group(2) or "")
        for m in found
        if m and not m.group(1).startswith("./")
    ]


def not_fixed(text: str, *, also_github: bool) -> list[str]:
    return [
        action
        for action, comment in uses(text)
        if (also_github or not action.startswith("actions/"))
        and not (PINNED.match(action) and comment)
    ]


def test_tag_branch_and_missing_comment_are_found():
    no_comment = f"other/thing@{'a' * 40}"
    sample = (
        "      - uses: actions/checkout@v4\n"
        "      - uses: some/thing@main\n"
        f"      - uses: {no_comment}\n"
        f"      - uses: good/thing/sub@{'b' * 40}  # v1.2.3\n"
        "      - uses: ./.github/actions/setup-uv\n"
    )
    assert not_fixed(sample, also_github=True) == [
        "actions/checkout@v4",
        "some/thing@main",
        no_comment,
    ]
    assert not_fixed(sample, also_github=False) == ["some/thing@main", no_comment]


@pytest.mark.parametrize("name", RELEASES)
def test_release_build_uses_only_fixed_actions_and_no_cache(name):
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    assert uses(text), name
    assert not_fixed(text, also_github=True) == [], (
        f"{name}: fix these to a full commit with the version in a comment"
    )
    assert [a for a, _ in uses(text) if "cache" in a.lower()] == [], (
        f"{name}: a release build restores no cache"
    )


def test_workflows_with_a_write_permission_use_no_outside_action_by_tag():
    bad = {}
    for f in sorted(WORKFLOWS.glob("*.y*ml")):
        text = f.read_text(encoding="utf-8")
        if WRITE.search(text) and not_fixed(text, also_github=False):
            bad[f.name] = not_fixed(text, also_github=False)
    assert bad == {}, "fix these to a full commit with the version in a comment"
