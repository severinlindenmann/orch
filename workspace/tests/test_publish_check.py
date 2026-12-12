"""ORCH-3207: offline checks use exactly the upload preparation paths."""

import json

import pytest
from conftest import turn_on

from orch import publish
from orch.errors import Refused


@pytest.fixture(autouse=True)
def no_upload(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("A local check must not upload, encrypt or connect")

    monkeypatch.setattr(publish, "_api", unexpected)
    monkeypatch.setattr(publish, "encrypt", unexpected)


def test_cli_checks_without_connection(proj, run):
    turn_on(proj, "publish")
    path = proj / "Grüsse report.txt"
    path.write_text("Quarterly report\r\n", encoding="utf-8")
    code, out, err = run("publish", "check", str(path))
    assert code == 0, err
    assert "Secret check passed" in out and "Next: orch publish file" in out
    assert not (proj / ".orch/secrets/publish.json").exists()
    code, out, err = run("publish", "check", str(path), "--json")
    assert code == 0, err
    assert json.loads(out) == {"ok": True, "kind": "file"}


def test_page_bundle_reports_skipped_files(proj):
    folder = proj / "site"
    folder.mkdir()
    (folder / "index.html").write_text("<script>if (e.key === 'Escape') close();</script>")
    (folder / "credentials.json").write_text('{"password":"hunter2"}')
    result = publish.check(proj, folder)
    assert result == {"ok": True, "kind": "folder", "files": ["index.html"], "skipped": ["credentials.json"]}


def test_a_folder_check_does_not_read_contents(proj, run):
    """ORCH-4021 (owner): what is inside the files is not scanned, so this folder passes."""
    turn_on(proj, "publish")
    folder = proj / "site"
    folder.mkdir()
    for name in ("index.html", "other.txt"):
        (folder / name).write_text("password: hunter2")
    code, out, err = run("publish", "check", str(folder))
    assert code == 0, err
    assert publish.bundle(folder, root=proj)


def test_a_binary_video_passes_the_check(proj):
    """Compressed video was always refused by the content scan; contents are not read any more."""
    path = proj / "clip.mp4"
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 400)
    assert publish.check(proj, path) == {"ok": True, "kind": "file"}


def test_a_secret_in_a_name_is_still_refused_and_never_quoted(proj):
    token = "ghp_" + "A1b2C3d4E5" * 3  # built at run time
    path = proj / f"{token}.txt"
    path.write_text("Quarterly report")
    with pytest.raises(Refused) as e:
        publish.check(proj, path)
    assert token not in str(e.value) and "ghp_" not in str(e.value)
    folder = proj / "site"
    (folder / "sub").mkdir(parents=True)
    (folder / "index.html").write_text("<p>Hello</p>")
    (folder / "sub" / f"{token}.txt").write_text("x")
    with pytest.raises(Refused) as e:
        publish.check(proj, folder)
    assert token not in str(e.value)


def test_a_folder_still_leaves_out_secret_looking_files(proj):
    folder = proj / "site"
    folder.mkdir()
    (folder / "index.html").write_text("<p>Hello</p>")
    for name in ("id_rsa", "key.pem", "credentials.json"):
        (folder / name).write_text("x")
    result = publish.check(proj, folder)
    assert result["files"] == ["index.html"]
    assert sorted(result["skipped"]) == ["credentials.json", "id_rsa", "key.pem"]


def test_app_uses_pack_rules_including_manifest_flags(proj):
    folder = proj / "app"
    folder.mkdir()
    (folder / "app.toml").write_text('name = "demo"\nstack = "static"\nauth = true\n')
    (folder / "index.html").write_text("<p>Hello</p>")
    assert publish.check(proj, folder) == {"ok": True, "kind": "app"}
    # Apps include this file; page bundles leave it out. Its contents are not read (ORCH-4021).
    (folder / "credentials.json").write_text('{"password":"hunter2"}')
    assert publish.check(proj, folder) == {"ok": True, "kind": "app"}
    assert publish.pack(folder, root=proj, name="demo")


def test_check_does_not_cache_a_pass(proj):
    path = proj / "report.txt"
    path.write_text("Quarterly report")
    publish.check(proj, path)
    path.write_text("password: hunter2")
    assert publish.check(proj, path) == {"ok": True, "kind": "file"}  # contents are not read (ORCH-4021)


def test_missing_path_has_next_step(proj):
    with pytest.raises(Refused, match="Give an existing path"):
        publish.check(proj, proj / "missing")
