"""ORCH-6325: scripts/known_flaws.py reports a held version with a known flaw once a fixed version exists."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("known_flaws", ROOT / "scripts" / "known_flaws.py")
kf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kf)


def flaw(vid, name, *events, aliases=(), withdrawn=False, kind="ECOSYSTEM"):
    out = {
        "id": vid,
        "aliases": list(aliases),
        "affected": [
            {
                "package": {"ecosystem": "PyPI", "name": name},
                "ranges": [{"type": kind, "events": list(events)}],
            }
        ],
    }
    return {**out, "withdrawn": "2026-01-01T00:00:00Z"} if withdrawn else out


def osv(flaws: dict[tuple[str, str], list[dict]]):
    """A stand-in for the OSV API: {(name, version): [flaw]}."""
    by_id = {f["id"]: f for rows in flaws.values() for f in rows}

    def fetch(url, body=None):
        if body is None:
            return by_id[url.rsplit("/", 1)[1]]
        return {
            "results": [
                {"vulns": [{"id": f["id"]} for f in flaws.get((q["package"]["name"], q["version"]), [])]}
                for q in body["queries"]
            ]
        }

    return fetch


INTRO = {"introduced": "0"}


def test_a_flaw_with_a_fixed_version_is_reported_and_one_without_is_not():
    fetch = osv(
        {
            ("pypdf", "7.1.1"): [flaw("GHSA-a", "pypdf", INTRO, {"fixed": "7.4.2"})],
            ("pillow", "13.0.0"): [flaw("GHSA-b", "pillow", INTRO)],
        }
    )
    fixable, open_ = kf.check([("pillow", "13.0.0"), ("pypdf", "7.1.1"), ("six", "1.17.0")], fetch)
    assert fixable == [("pypdf", "7.1.1", "GHSA-a", "7.4.2")]
    assert open_ == [("pillow", "13.0.0", "GHSA-b")]


def test_the_fix_is_the_one_of_the_line_the_held_version_is_on():
    two_lines = flaw("GHSA-c", "Py_Yaml", INTRO, {"fixed": "5.4"}, {"introduced": "6.0"}, {"fixed": "6.0.9"})
    fixable, _ = kf.check([("py-yaml", "6.0.5")], osv({("py-yaml", "6.0.5"): [two_lines]}))
    assert fixable == [("py-yaml", "6.0.5", "GHSA-c", "6.0.9")]


def test_one_flaw_under_two_names_is_one_line_and_withdrawn_or_commit_ranges_do_not_count():
    fetch = osv(
        {
            ("a", "1.0"): [
                flaw("GHSA-d", "a", INTRO, aliases=["CVE-1"]),
                flaw("PYSEC-d", "a", INTRO, {"fixed": "1.1"}, aliases=["CVE-1"]),
            ],
            ("b", "1.0"): [flaw("GHSA-e", "b", INTRO, {"fixed": "2.0"}, withdrawn=True)],
            ("c", "1.0"): [flaw("GHSA-f", "c", INTRO, {"fixed": "abc123"}, kind="GIT")],
        }
    )
    fixable, open_ = kf.check([("a", "1.0"), ("b", "1.0"), ("c", "1.0")], fetch)
    assert fixable == [("a", "1.0", "PYSEC-d", "1.1")]
    assert open_ == [("c", "1.0", "GHSA-f")]


def test_more_than_one_page_of_answers_is_read():
    one = flaw("GHSA-g", "a", INTRO, {"fixed": "2.0"})

    def fetch(url, body=None):
        if body is None:
            return one
        if "page_token" not in body["queries"][0]:
            return {"results": [{"next_page_token": "t"}]}
        return {"results": [{"vulns": [{"id": "GHSA-g"}]}]}

    assert kf.check([("a", "1.0")], fetch)[0] == [("a", "1.0", "GHSA-g", "2.0")]


def lock(path: Path, **versions):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(
            f'[[package]]\nname = "{n}"\nversion = "{v}"\nsource = {{ registry = "https://pypi.org/simple" }}\n\n'
            for n, v in versions.items()
        )
        + '[[package]]\nname = "orch"\nversion = "0"\nsource = { editable = "." }\n'
    )


def test_the_held_versions_are_the_tested_list_and_without_it_the_lock_files(tmp_path):
    lock(tmp_path / "workspace" / "uv.lock", pypdf="7.1.1")
    lock(tmp_path / "workspace-addons" / "files" / "uv.lock", pypdf="7.4.2")
    assert kf.held(tmp_path) == [("pypdf", "7.1.1"), ("pypdf", "7.4.2")]
    (tmp_path / "workspace" / "tested-versions.txt").write_text("# made\npypdf==7.4.2\n")
    assert kf.held(tmp_path) == [("pypdf", "7.4.2")]


def test_the_real_tree_has_versions_to_ask_about():
    names = {n for n, _ in kf.held(ROOT)}
    assert {"pypdf", "pillow"} <= names


@pytest.mark.parametrize(
    ("answers", "code", "words"),
    [
        ({("pypdf", "7.1.1"): [flaw("GHSA-a", "pypdf", INTRO, {"fixed": "7.4.2"})]}, 1, "fixed in 7.4.2"),
        ({("pypdf", "7.1.1"): [flaw("GHSA-b", "pypdf", INTRO)]}, 0, "no fixed version yet"),
        ({}, 0, "no known flaw with a fix"),
    ],
)
def test_the_exit_code_says_whether_work_is_needed(tmp_path, capsys, answers, code, words):
    lock(tmp_path / "workspace" / "uv.lock", pypdf="7.1.1")
    assert kf.main(["--root", str(tmp_path)], osv(answers)) == code
    assert words in capsys.readouterr().out


def test_an_unreachable_database_is_red_and_says_so(tmp_path, capsys):
    lock(tmp_path / "workspace" / "uv.lock", pypdf="7.1.1")

    def fetch(url, body=None):
        raise OSError("timed out")

    assert kf.main(["--root", str(tmp_path)], fetch) == 2
    assert "could not ask" in capsys.readouterr().out


def test_the_workflow_runs_the_script_and_the_ci_nightly_starts_it():
    wf = (ROOT / ".github" / "workflows" / "known-flaws.yml").read_text()
    assert "scripts/known_flaws.py" in wf
    assert "      nightly:\n" in wf and "cron:" not in wf.split("\njobs:")[0].split("\non:\n")[1]
    assert "known-flaws.yml" in (ROOT / ".github" / "workflows" / "ci.yml").read_text()


def test_a_list_without_a_version_is_red_not_green(tmp_path, capsys):
    lock(tmp_path / "workspace" / "uv.lock", pypdf="7.1.1")
    (tmp_path / "workspace" / "tested-versions.txt").write_text("# nothing\n")
    assert kf.main(["--root", str(tmp_path)], osv({})) == 2
    assert "nothing was checked" in capsys.readouterr().out
