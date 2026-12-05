"""Actions in CI are fixed to a full commit where a moved tag could do harm (ORCH-3113).

- The release workflows build the relay and publish programs whose SHA-256 servers trust: every action there is
  fixed to a commit, with the version in a comment, and no build cache is restored into the build.
- A workflow that gives any job a write permission uses no outside action by tag or branch.
- An action or workflow of this repo (./...) is followed: a release build, or a job with a write permission, reaches
  no outside action by tag or branch through it.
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
LOCAL = re.compile(r"^\s*(?:-\s*)?uses:\s*\./(\S+)", re.MULTILINE)
JOB = re.compile(r"^  [\w-]+:\s*(?:#.*)?$", re.MULTILINE)


def uses(text: str) -> list[tuple[str, str]]:
    """(action, comment) for every `uses:` line; actions and workflows of this repo (./...) are left out."""
    found = [USES.match(line) for line in text.splitlines()]
    return [(m.group(1), m.group(2) or "") for m in found if m and not m.group(1).startswith("./")]


def not_fixed(text: str, *, also_github: bool) -> list[str]:
    return [
        action
        for action, comment in uses(text)
        if (also_github or not action.startswith("actions/")) and not (PINNED.match(action) and comment)
    ]


def reached(text: str, root: Path, seen: frozenset = frozenset()) -> str:
    """The text plus every action and workflow of this repo it uses, followed all the way down."""
    out = [text]
    for path in LOCAL.findall(text):
        f = root / path
        f = (
            f
            if f.is_file()
            else next((c for c in (f / "action.yml", f / "action.yaml") if c.is_file()), None)
        )
        assert f is not None, f"./{path} is not in this repo"
        if f not in seen:
            out.append(reached(f.read_text(encoding="utf-8"), root, seen | {f}))
    return "\n".join(out)


def write_jobs(text: str) -> list[str]:
    """The text of every job that holds a write permission (all jobs when the workflow grants one to all)."""
    head, _, body = text.partition("\njobs:\n")
    starts = [m.start() for m in JOB.finditer(body)]
    blocks = [body[a:b] for a, b in zip(starts, starts[1:] + [len(body)])]
    return blocks if WRITE.search(head) else [b for b in blocks if WRITE.search(b)]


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


def test_local_actions_are_followed_and_write_jobs_are_found(tmp_path):
    (tmp_path / ".github/actions/setup").mkdir(parents=True)
    (tmp_path / ".github/workflows").mkdir()
    (tmp_path / ".github/actions/setup/action.yml").write_text(
        "    - uses: some/thing@v5\n", encoding="utf-8"
    )
    (tmp_path / ".github/workflows/called.yml").write_text(
        "      - uses: ./.github/actions/setup\n", encoding="utf-8"
    )
    sample = (
        "permissions:\n  contents: read\njobs:\n"
        "  reads:\n    steps:\n      - uses: other/thing@main\n"
        "  writes:  # starts a run\n    permissions:\n      actions: write\n"
        "    steps:\n      - uses: ./.github/actions/setup\n"
        "  calls:\n    permissions:\n      contents: write\n    uses: ./.github/workflows/called.yml\n"
    )
    jobs = write_jobs(sample)
    assert [j.split(":")[0].strip() for j in jobs] == ["writes", "calls"]
    assert [not_fixed(reached(j, tmp_path), also_github=False) for j in jobs] == [
        ["some/thing@v5"],
        ["some/thing@v5"],
    ]
    assert len(write_jobs(sample.replace("contents: read", "contents: write", 1))) == 3


def test_release_builds_and_write_jobs_reach_no_outside_action_by_tag_through_this_repo():
    root = WORKFLOWS.parents[1]
    bad = {}
    for f in sorted(WORKFLOWS.glob("*.y*ml")):
        text = f.read_text(encoding="utf-8")
        release = f.name in RELEASES
        for part in [text] if release else write_jobs(text):
            found = not_fixed(reached(part, root), also_github=release)
            if found:
                bad.setdefault(f.name, []).extend(found)
    assert bad == {}, "fix these to a full commit with the version in a comment"
