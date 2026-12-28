"""ORCH-3207: offline checks use exactly the upload preparation paths."""

import io
import json
import tarfile

import pytest
from conftest import turn_on

from orch import publish, tickets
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
    assert publish.check(proj, folder) == {"ok": True, "kind": "app", "name": "demo", "skipped": []}
    # Left out of an app as of a page bundle, and named (ORCH-5479). Its contents are not read (ORCH-4021).
    (folder / "credentials.json").write_text('{"password":"hunter2"}')
    assert publish.check(proj, folder)["skipped"] == ["credentials.json"]
    assert publish.pack(folder, root=proj, name="demo")


def test_an_app_check_names_the_files_it_leaves_out_and_the_next_step(proj, run):
    """ORCH-5479: secrets.py and secrets.js stayed behind in silence and the check said ok."""
    turn_on(proj, "publish")
    folder = proj / "app"
    (folder / "lib").mkdir(parents=True)
    (folder / "app.toml").write_text('name = "demo"\nstack = "static"\n')
    for name in ("index.html", "main.py", "secrets.py", "secrets_store.py", "lib/secrets.js"):
        (folder / name).write_text("x = 1\n")
    report: dict = {}
    data = publish.pack(folder, root=proj, name="demo", report=report)
    assert report == {"skipped": ["lib/secrets.js", "secrets.py"]}
    names = tarfile.open(fileobj=io.BytesIO(data)).getnames()
    assert sorted(names) == ["app.toml", "index.html", "main.py", "secrets_store.py"]
    code, out, err = run("publish", "check", str(folder))
    assert code == 0, err
    assert "Left out (look like secrets): lib/secrets.js, secrets.py" in out
    assert "rename it" in out and "orch publish env set demo NAME" in out
    code, out, err = run("publish", "check", str(folder), "--json")
    assert json.loads(out)["skipped"] == ["lib/secrets.js", "secrets.py"]


def test_an_app_leaves_out_a_secrets_folder_and_names_it(proj, run):
    """#6842: a plain-named file in secrets/ went to the server, while a folder share left it out."""
    turn_on(proj, "publish")
    folder = proj / "app"
    for d in ("lib/Secrets", "secrets/deep", "empty/secrets"):
        (folder / d).mkdir(parents=True)
    (folder / "app.toml").write_text('name = "demo"\nstack = "static"\n')
    for name in ("index.html", "lib/a.js", "lib/Secrets/b.txt", "secrets/db.txt", "secrets/deep/c.txt"):
        (folder / name).write_text("x = 1\n")
    report: dict = {}
    data = publish.pack(folder, root=proj, name="demo", report=report)
    names = tarfile.open(fileobj=io.BytesIO(data)).getnames()
    assert sorted(names) == ["app.toml", "index.html", "lib/a.js"]
    assert report == {"skipped": ["lib/Secrets/", "secrets/"]}, "an empty one is not worth a line"
    code, out, err = run("publish", "check", str(folder))
    assert code == 0, err
    assert "Left out (look like secrets): lib/Secrets/, secrets/" in out and "rename it" in out


def test_a_left_out_app_file_with_a_secret_in_its_name_is_not_quoted(proj):
    folder = proj / "app"
    folder.mkdir()
    (folder / "app.toml").write_text('name = "demo"\nstack = "static"\n')
    (folder / "index.html").write_text("<p>Hello</p>")
    token = "ghp_" + "A1b2C3d4E5" * 3  # built at run time
    (folder / f"secrets.{token}.txt").write_text("x")
    assert publish.check(proj, folder)["skipped"] == [publish.NAME_HIDDEN]


def test_check_does_not_cache_a_pass(proj):
    path = proj / "report.txt"
    path.write_text("Quarterly report")
    publish.check(proj, path)
    path.write_text("password: hunter2")
    assert publish.check(proj, path) == {"ok": True, "kind": "file"}  # contents are not read (ORCH-4021)


def test_missing_path_has_next_step(proj):
    with pytest.raises(Refused, match="Give an existing path"):
        publish.check(proj, proj / "missing")


# ORCH-4024 (security review of ORCH-4021): a single file follows the folder's left-out rule by name, so a
# lone .env or key file is never shared unchecked now that contents are not scanned.
@pytest.mark.parametrize(
    "name",
    [".env", ".env.production", "id_rsa", "id_ed25519.pub", "server.pem", "tls.key", "credentials.json"],
)
def test_a_single_secret_looking_file_is_refused(proj, name):
    path = proj / name
    path.write_text("TOKEN=abc\n")
    for step in (lambda: publish.check(proj, path), lambda: publish.share_file(proj, path, None, False)):
        with pytest.raises(Refused) as e:
            step()
        assert "never shares" in str(e.value) and "abc" not in str(e.value)


def test_a_single_env_file_is_refused_by_the_cli(proj, run):
    turn_on(proj, "publish")
    (proj / ".env").write_text("DB_PASS=hunter2\n")
    code, out, err = run("publish", "check", str(proj / ".env"))
    assert code != 0 and "never shares" in out + err and "hunter2" not in out + err


@pytest.mark.parametrize(
    "rel", [".orch/secrets/keys.json", ".orch/config.toml", "secrets/db.txt", ".ssh/config", "a/.git/HEAD"]
)
def test_a_file_in_a_left_out_folder_is_refused(proj, rel):
    path = proj / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    with pytest.raises(Refused, match="never shares"):
        publish.check(proj, path)


def test_a_plain_file_in_a_hidden_folder_names_the_folder(proj):
    """ORCH-4159 (e2e r12 #12): a plain .md inside a hidden folder was told it "looks like a key"."""
    path = proj / "work" / ".drafts" / "r12-smoke.md"
    path.parent.mkdir(parents=True)
    path.write_text("# hi")
    with pytest.raises(Refused) as e:
        publish.check(proj, path)
    assert "inside the hidden folder .drafts; move it to a plain folder" in str(e.value)
    assert "looks like a key" not in str(e.value)
    (proj / "secrets").mkdir()
    (proj / "secrets" / "a.md").write_text("x")
    with pytest.raises(Refused, match="inside the folder secrets"):
        publish.check(proj, proj / "secrets" / "a.md")
    with pytest.raises(
        Refused, match="looks like a key or a secrets file"
    ):  # the key-name case keeps its words
        (proj / "id_rsa").write_text("x")
        publish.check(proj, proj / "id_rsa")


def test_a_link_to_a_key_file_is_refused(proj):
    (proj / "id_rsa").write_text("x")
    (proj / "notes.txt").symlink_to(proj / "id_rsa")
    with pytest.raises(Refused, match="never shares"):
        publish.check(proj, proj / "notes.txt")


def test_ticket_files_and_dashboard_uploads_under_orch_still_share(proj):
    for rel in (".orch/tickets/t_abc123/files/report.pdf", ".orch/run/share/s-x1/photo.jpg", "docs/plan.md"):
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        assert publish.check(proj, path) == {"ok": True, "kind": "file"}, rel
    bad = proj / ".orch/tickets/t_abc123/files/.env"
    bad.write_text("x")
    with pytest.raises(Refused, match="never shares"):
        publish.check(proj, bad)


def test_a_file_made_for_a_ticket_shares_from_its_artifacts_folder(proj):
    """ORCH-6244: helpers write their files into the folder `orch ticket artifacts-dir` gives, so that folder
    is asked for here, not spelled out. The left-out rule still holds below it, and nothing else in .orch
    opens."""
    tid = tickets.create(proj, "Clip", by="agent:test")["id"]
    made = tickets.artifacts_dir(proj, tid)
    (made / "clip.mp4").write_bytes(b"demo")
    assert publish.check(proj, made / "clip.mp4") == {"ok": True, "kind": "file"}
    for rel in (".env", "secrets/a.txt", ".hidden/a.txt"):
        bad = made / rel
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("x")
        with pytest.raises(Refused, match="never shares"):
            publish.check(proj, bad)
    (proj / ".orch" / "secrets").mkdir(exist_ok=True)
    (proj / ".orch" / "secrets" / "keys.json").write_text("{}")
    (made / "notes.txt").symlink_to(proj / ".orch" / "secrets" / "keys.json")
    other = made.parent / "evidence" / "a.txt"
    other.parent.mkdir(exist_ok=True)
    other.write_text("x")
    for path in (made / "notes.txt", other):
        with pytest.raises(Refused, match="never shares"):
            publish.check(proj, path)


def test_a_folder_leaves_out_a_secrets_folder(proj):
    folder = proj / "site"
    (folder / "secrets").mkdir(parents=True)
    (folder / "index.html").write_text("<p>Hello</p>")
    (folder / "secrets" / "db.txt").write_text("x")
    assert publish.check(proj, folder)["files"] == ["index.html"]


# ORCH-6258: a folder follows the single file's rule on where it sits, also when reached through a link.
@pytest.mark.parametrize(
    "rel",
    [
        ".orch",
        ".orch/secrets/site",
        ".orch/tickets/t_abc123/evidence",
        ".orch/tickets/t_abc123/files/.hidden",
        "secrets/site",
        ".drafts/site",
        ".drafts",
    ],
)
def test_a_folder_in_a_left_out_place_is_refused_like_its_files(proj, rel):
    folder = proj / rel
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text("<p>Hello</p>")
    (proj / "plain").symlink_to(folder, target_is_directory=True)
    for path in (folder, proj / "plain"):
        with pytest.raises(Refused, match="Nothing was shared|workspace root"):
            publish.check(proj, path)
        with pytest.raises(Refused, match="Nothing was shared|workspace root"):
            publish.share_file(proj, path, None, False)


def test_ticket_files_and_dashboard_upload_folders_under_orch_still_share(proj):
    for rel in (".orch/tickets/t_abc123/files", ".orch/tickets/t_abc123/files/site", ".orch/run/share/s-x1"):
        folder = proj / rel
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text("<p>Hello</p>")
        assert publish.check(proj, folder)["files"], rel


def test_a_folder_named_over_a_parent_step_still_shares(proj):
    (proj / "work").mkdir()
    (proj / "site").mkdir()
    (proj / "site" / "index.html").write_text("<p>Hello</p>")
    assert publish.check(proj, proj / "work" / ".." / "site")["files"] == ["index.html"]


@pytest.mark.parametrize("rel", [".orch/secrets/app", ".orch/tickets/t_abc123/evidence", "secrets/app"])
def test_an_app_folder_in_a_left_out_place_is_refused_too(proj, rel):
    folder = proj / rel
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "app.toml").write_text('name = "demo"\nstack = "static"\n')
    (folder / "index.html").write_text("<p>Hello</p>")
    (proj / "plain").symlink_to(folder, target_is_directory=True)
    for path in (folder, proj / "plain"):
        with pytest.raises(Refused, match="Nothing was shared"):
            publish.check(proj, path)
        with pytest.raises(Refused, match="Nothing was shared"):
            publish.pack(path, root=proj, name="demo")
