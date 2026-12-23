"""Actions in CI are fixed to a full commit where a moved tag could do harm (ORCH-3113).

- The release workflows build the relay and publish programs whose SHA-256 servers trust: every action there is
  fixed to a commit, with the version in a comment, and no build cache is restored into the build.
- A workflow that gives any job a write permission uses no outside action by tag or branch.
- An action or workflow of this repo (./...) is followed: a release build, or a job with a write permission, reaches
  no outside action by tag or branch through it.
Plain text, like check_ci_timeouts.py: a `uses` key is read wherever YAML lets it stand, in block style
(`- uses: x`), in flow style (`- {uses: x, with: {...}}`) and with quotes; the same for a write permission
(`permissions: {contents: write}`) and a job written on one line (ORCH-3140).
"""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
RELEASES = ("relay-release.yml", "publish-release.yml")
# a `uses` key: first on its line (after `- ` or not), or after `{` or `,` in flow style; key and value may be quoted
USES = re.compile(r"""(?:^\s*(?:-\s+)?|[{,]\s*)["']?uses["']?\s*:\s*["']?([^\s"',{}#]+)""")
COMMENT = re.compile(r"\s#\s*(\S.*)$")
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
WRITE = re.compile(
    r"""^\s+["']?[a-z-]+["']?:\s*["']?write\b|^permissions:\s*["']?write-all"""
    r"""|permissions["']?\s*:\s*\{[^}\n]*:\s*["']?write\b""",
    re.MULTILINE,
)
JOB = re.compile(r"""^  ["']?[\w-]+["']?\s*:""", re.MULTILINE)


def all_uses(text: str) -> list[tuple[str, str]]:
    """(action, comment at the end of its line) for every `uses` key outside a comment line."""
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        note = COMMENT.search(line)
        out += [(m.group(1), note.group(1) if note else "") for m in USES.finditer(line)]
    return out


def uses(text: str) -> list[tuple[str, str]]:
    """(action, comment) for every `uses` key; actions and workflows of this repo (./...) are left out."""
    return [(a, c) for a, c in all_uses(text) if not a.startswith("./")]


def not_fixed(text: str, *, also_github: bool) -> list[str]:
    return [
        action
        for action, comment in uses(text)
        if (also_github or not action.startswith("actions/")) and not (PINNED.match(action) and comment)
    ]


def reached(text: str, root: Path, seen: frozenset = frozenset()) -> str:
    """The text plus every action and workflow of this repo it uses, followed all the way down."""
    out = [text]
    for path in [a[2:] for a, _ in all_uses(text) if a.startswith("./")]:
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


def test_flow_style_and_quoted_lines_are_read_too(tmp_path):
    pin = "b" * 40
    sample = (
        "      - {uses: actions/checkout@v4, with: {fetch-depth: 0}}\n"
        "      - { name: x, uses: 'some/thing@main' }\n"
        '      - "uses": "other/thing@v2"\n'
        f"      - {{uses: good/thing@{pin}, with: {{a: 1}}}}  # v1.2.3\n"
        f"      - {{name: no version, uses: bare/thing@{pin}}}\n"
        "      # - uses: commented/out@main\n"
        "      - run: echo it uses: nothing\n"
        "      - {uses: ./.github/actions/setup}\n"
    )
    assert not_fixed(sample, also_github=True) == [
        "actions/checkout@v4",
        "some/thing@main",
        "other/thing@v2",
        f"bare/thing@{pin}",
    ]
    assert not_fixed(sample, also_github=False) == [
        "some/thing@main",
        "other/thing@v2",
        f"bare/thing@{pin}",
    ]
    # a local action named in flow style is followed, and write permissions in flow style or quotes are found
    (tmp_path / ".github/actions/setup").mkdir(parents=True)
    (tmp_path / ".github/actions/setup/action.yml").write_text(
        "    - {uses: inner/thing@v5}\n", encoding="utf-8"
    )
    assert not_fixed(reached(sample, tmp_path), also_github=False)[-1] == "inner/thing@v5"
    jobs = (
        "permissions:\n  contents: read\njobs:\n"
        "  reads:\n    permissions: {contents: read}\n    steps:\n      - {uses: a/b@main}\n"
        "  flow:\n    permissions: {contents: read, actions: write}\n    steps:\n      - {uses: c/d@main}\n"
        "  quoted:\n    permissions:\n      'contents': \"write\"\n    steps:\n      - {uses: e/f@main}\n"
        "  one-line: {permissions: {issues: write}, steps: [{uses: g/h@main}]}\n"
    )
    found = write_jobs(jobs)
    assert [j.split(":")[0].strip() for j in found] == ["flow", "quoted", "one-line"]
    assert [not_fixed(j, also_github=False) for j in found] == [["c/d@main"], ["e/f@main"], ["g/h@main"]]
    all_write = jobs.replace("permissions:\n  contents: read", "permissions: {contents: write}", 1)
    assert len(write_jobs(all_write)) == 4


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


@pytest.mark.parametrize(
    "name",
    [
        "relay.yml",
        "publish.yml",
        "e2e.yml",
        "e2e-w2w.yml",
        "mobile.yml",
        "transcription.yml",
        "testflight.yml",
    ],
)
def test_rust_and_testflight_workflows_reach_only_pinned_third_party_actions(name):
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    assert not_fixed(reached(text, WORKFLOWS.parents[1]), also_github=False) == [], name


NO_CACHE_ON_TEST_BRANCH = "if: ${{ !startsWith(github.ref_name, 'release-test/') }}"
CACHE_STEP = re.compile(r"uses:\s*\S*cache", re.I)


@pytest.mark.parametrize("part", ["relay", "publish"])
def test_no_build_cache_on_the_release_keepers_test_branch(part):
    """ORCH-5297: the program built on release-test/<n>-<commit> can be the one a release deploys, and GitHub
    keeps caches per branch (or tag) name. Up to the release build, the one step that restores a cache is
    skipped under that name, and no other step restores one, neither here nor in an action of this repo."""
    text = (WORKFLOWS / f"{part}.yml").read_text(encoding="utf-8")
    before, build, _ = text.partition("cargo build --release")
    assert build, "no release build found: update this test when the build changes"
    lines = [x for x in before.splitlines() if not x.lstrip().startswith("#")]
    at = [i for i, x in enumerate(lines) if CACHE_STEP.search(x)]
    assert len(at) == 1 and "Swatinem/rust-cache@" in lines[at[0]], [lines[i] for i in at]
    assert lines[at[0] + 1].split("  #")[0].strip() == NO_CACHE_ON_TEST_BRANCH
    local = reached("\n".join(lines), WORKFLOWS.parents[1])[len("\n".join(lines)) :]
    assert not CACHE_STEP.search(local), "an action of this repo restores a cache before the release build"
    for body in ("\n".join(lines), local):
        assert not re.search(r"^\s+cache\s*:", body, re.MULTILINE), "a setup step with its own cache"
