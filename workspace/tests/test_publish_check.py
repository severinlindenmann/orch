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


def test_reports_all_refused_files_without_values(proj, run):
    turn_on(proj, "publish")
    folder = proj / "site"
    folder.mkdir()
    for name in ("index.html", "other.txt"):
        (folder / name).write_text("password: hunter2")
    code, out, err = run("publish", "check", str(folder))
    assert code != 0
    assert "index.html" in err and "other.txt" in err
    assert "hunter2" not in out + err
    with pytest.raises(Refused) as upload:
        publish.bundle(folder, root=proj)
    assert str(upload.value) in err


def test_app_uses_pack_rules_including_manifest_flags(proj):
    folder = proj / "app"
    folder.mkdir()
    (folder / "app.toml").write_text('name = "demo"\nstack = "static"\nauth = true\n')
    (folder / "index.html").write_text("<p>Hello</p>")
    assert publish.check(proj, folder) == {"ok": True, "kind": "app"}
    # Apps include this file; page bundles leave it out.
    (folder / "credentials.json").write_text('{"password":"hunter2"}')
    with pytest.raises(Refused) as checked:
        publish.check(proj, folder)
    with pytest.raises(Refused) as packed:
        publish.pack(folder, root=proj, name="demo")
    assert str(checked.value) == str(packed.value)


def test_check_does_not_cache_a_pass(proj):
    path = proj / "report.txt"
    path.write_text("Quarterly report")
    publish.check(proj, path)
    path.write_text("password: hunter2")
    with pytest.raises(Refused):
        publish.share_file(proj, path, None, False)


def test_missing_path_has_next_step(proj):
    with pytest.raises(Refused, match="Give an existing path"):
        publish.check(proj, proj / "missing")
