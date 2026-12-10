import subprocess

from orch_dashboard import copychanges


def git(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@e.x", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def make(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "a.txt").write_text("one\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "start")
    git(tmp_path, "branch", "orch/t_abc123")
    git(tmp_path, "checkout", "-q", "orch/t_abc123")
    (tmp_path / "a.txt").write_text("one\ntwo\n")
    (tmp_path / "new.md").write_text("hello\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "work")
    git(tmp_path, "checkout", "-q", "-")


def test_listing_and_diff(tmp_path):
    make(tmp_path)
    got = copychanges.listing(tmp_path, "t_abc123")["files"]
    assert {f["path"]: (f["added"], f["removed"]) for f in got} == {"a.txt": (1, 0), "new.md": (1, 0)}
    code, data = copychanges.diff(tmp_path, "t_abc123", "a.txt")
    assert code == 200 and "+two" in data["diff"]


def test_refuses_unknown_names(tmp_path):
    make(tmp_path)
    assert copychanges.listing(tmp_path, "../x") == {"files": []}
    assert copychanges.diff(tmp_path, "t_abc123", "../../etc/passwd")[0] == 404
    assert copychanges.diff(tmp_path, "t_abc123", "README")[0] == 404


def test_orch_3709_a_name_with_glob_characters_shows_only_its_own_diff(tmp_path):
    make(tmp_path)
    git(tmp_path, "checkout", "-q", "orch/t_abc123")
    (tmp_path / "r[ab].txt").write_text("own\n")
    (tmp_path / "ra.txt").write_text("other\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "more")
    git(tmp_path, "checkout", "-q", "-")
    code, data = copychanges.diff(tmp_path, "t_abc123", "r[ab].txt")
    assert code == 200 and "+own" in data["diff"] and "+other" not in data["diff"]


def test_orch_3709_a_cut_name_is_never_asked_for_by_its_shown_form(tmp_path):
    make(tmp_path)
    git(tmp_path, "checkout", "-q", "orch/t_abc123")
    long = "x" * 240 + ".txt"  # long enough with its folder to be cut at 300
    (tmp_path / ("d" * 70)).mkdir()
    (tmp_path / ("d" * 70) / long).write_text("cut\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "long")
    git(tmp_path, "checkout", "-q", "-")
    shown = next(f for f in copychanges.listing(tmp_path, "t_abc123")["files"] if f["path"].startswith("d"))
    assert shown["exact"] is False
    assert copychanges.diff(tmp_path, "t_abc123", shown["path"])[0] == 404
