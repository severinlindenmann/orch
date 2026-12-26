"""The phone suite starts for every file the phone reads, and only for those.

GitHub gives this account five Macs at a time. From 18 to 25 Dec 124 of 181 phone runs of single pull requests (about
30 minutes each) were started by contract texts and examples no phone test opens, and queue groups waited for a Mac.
ci.yml's filter `mobile` now names what is read; this test reads the phone's Swift files and goes red when one opens a
contract file the filter does not cover. Plain text over the files (no YAML package), like test_ci_w2w.py.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
CONTRACTS = ROOT / "contracts"
SWIFT = sorted((ROOT / "mobile").rglob("*.swift"))
# a path under contracts/ in a string: whole ("contracts/vectors/x.json") or after a helper that adds the folder
# ("examples/message/x.json", ReviewTests.swift)
READ = re.compile(r'"(?:contracts/)?((?:addons|examples|look|review|vectors)/[^"]*)"|"contracts/([^"]+)"')
REPO_FILE = re.compile(r'(?<![.\w])(?:root|repo)\.appendingPathComponent\("([^"]+)"')


def _globs() -> list[str]:
    m = re.search(r"^            mobile: \[(.+)\]$", CI, re.MULTILINE)
    assert m, "ci.yml has no paths filter mobile"
    return re.findall(r"'([^']+)'", m.group(1))


def _glob_re(glob: str) -> re.Pattern[str]:
    out = ""
    for part in re.split(r"(\*\*|\*)", glob):
        out += ".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
    return re.compile(out + "$")


HIT = [_glob_re(g) for g in _globs()]


def _starts_the_suite(path: str) -> bool:
    return any(p.match(path) for p in HIT)


def _code(file: Path) -> str:
    return "\n".join(
        x for x in file.read_text(encoding="utf-8").splitlines() if not x.lstrip().startswith("//")
    )


def _read_by_the_phone() -> dict[str, str]:
    """{file under contracts/: the Swift file that opens it}; a folder or a name put together at run time counts whole."""
    found = {}
    for swift in SWIFT:
        for m in READ.finditer(_code(swift)):
            name = m.group(1) or m.group(2)
            if "\\(" in name:  # "vectors/chat-groups/\(name).json": every file of that folder
                name = name.split("\\(", 1)[0].rpartition("/")[0]
            at = CONTRACTS / name
            for f in [at] if at.is_file() else at.rglob("*") if at.is_dir() else []:
                if f.is_file():
                    found[f.relative_to(ROOT).as_posix()] = swift.name
    return found


def test_every_contract_file_a_phone_test_opens_starts_the_suite():
    read = _read_by_the_phone()
    # the scan sees each way of reading: by full path, through a helper, a folder, a name put together at run time
    for f in (
        "vectors/mute-v1.json",
        "examples/message/valid-question-review.json",
        "vectors/ticket-view-v1.json",
    ):
        assert f"contracts/{f}" in read, f
    for folder in ("look/icons", "vectors/blocks", "vectors/chat-groups"):
        assert any(f.startswith(f"contracts/{folder}/") for f in read), folder
    missing = {f: by for f, by in read.items() if not _starts_the_suite(f)}
    assert not missing, f"add to the filter mobile in .github/workflows/ci.yml: {missing}"


def test_the_source_of_every_copy_among_the_phone_fixtures_starts_the_suite():
    copies = {f.name for f in (ROOT / "mobile" / "OrchMobileTests" / "Fixtures").iterdir()}
    sources = [
        f.relative_to(ROOT).as_posix()
        for d in ("vectors", "review")
        for f in (CONTRACTS / d).iterdir()
        if f.name in copies
    ]
    assert len(sources) >= 5
    assert not [f for f in sources if not _starts_the_suite(f)]


def test_phone_tests_read_no_other_folder_of_the_repo():
    other = {
        (s.name, p)
        for s in SWIFT
        if s.parent.name.endswith("Tests")  # the app's own `root` is a folder on the phone
        for p in REPO_FILE.findall(_code(s))
        if not p.startswith(("contracts/", "mobile/"))
    }
    assert not other, f"the filter mobile in ci.yml knows only mobile/ and contracts/: {other}"


def test_contract_files_the_phone_never_opens_do_not_start_it():
    for f in ("contracts/relay-api.md", "contracts/crypto.md", "contracts/look.md", "contracts/examples/addon-view/a.json",
              "contracts/examples/agent-adapter/a.json", "contracts/review/automation.orch-addon.toml", "workspace/src/orch/cli.py"):  # fmt: skip
        assert not _starts_the_suite(f), f
    for f in (
        "mobile/project.yml",
        "mobile/OrchMobile/AppModel.swift",
        ".github/workflows/mobile.yml",
        "contracts/look.json",
    ):
        assert _starts_the_suite(f), f
    assert "contracts/examples/**" not in _globs()


def test_every_pattern_of_the_filter_still_names_a_file():
    files = [
        f.relative_to(ROOT).as_posix()
        for d in ("contracts", ".github/workflows", "mobile")
        for f in (ROOT / d).rglob("*")
    ]
    for glob, pattern in zip(_globs(), HIT, strict=True):
        assert any(pattern.match(f) for f in files), f"{glob} names nothing"
