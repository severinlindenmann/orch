import pytest
from conftest import SAMPLE

from orch_fleet.fleetfile import Refused, load, parse


def refused(text):
    with pytest.raises(Refused) as e:
        parse(text)
    return str(e.value)


def test_sample_reads(sample_text):
    ff = parse(sample_text)
    assert ff.install == "kunde-x"
    assert ff.server["roles"] == ["relay", "publish", "workspaces"]
    assert [w["name"] for w in ff.data["workspaces"]] == ["kunde-a", "kunde-b"]


def test_load_missing_file(tmp_path):
    with pytest.raises(Refused, match="no fleet file"):
        load(tmp_path / "nope.yaml")


def test_typo_names_its_line(sample_text):
    text = sample_text.replace(
        "    addons: [dashboard, usage, services]", "    adons: [dashboard, usage, services]"
    )
    line = text.splitlines().index("    adons: [dashboard, usage, services]") + 1
    msg = refused(text)
    assert msg.startswith(f"Line {line}:") and "'adons' is not a known name" in msg and "x-" in msg


def test_own_notes_are_kept(sample_text):
    ff = parse(sample_text.replace("install: kunde-x", "install: kunde-x\nx-owner: team blue"))
    assert ff.data["x-owner"] == "team blue"


def test_newer_format_says_update(sample_text):
    line = sample_text.splitlines().index("version: 1") + 1
    msg = refused(sample_text.replace("version: 1", "version: 2"))
    assert f"Line {line}" in msg and "format 2" in msg and "Update orch" in msg


def test_name_written_twice(sample_text):
    line = sample_text.splitlines().index("install: kunde-x") + 2
    msg = refused(sample_text.replace("install: kunde-x", "install: kunde-x\ninstall: kunde-y"))
    assert "written twice" in msg and msg.startswith(f"Line {line}:")


def test_bad_yaml_has_a_line():
    assert refused("version: 1\ninstall: [x\n").startswith("Line ")


def test_empty_file():
    assert "empty" in refused("")


def test_number_read_as_number_says_quotes(sample_text):
    text = sample_text.replace('"682fbae20f3428bcec4c117c57bea18d438c4758d972909b41dbe22884e0d6b8"', "1" * 64)
    assert "in quotes" in refused(text)


@pytest.mark.parametrize(
    ("old", "new", "words"),
    [
        ("    dashboard: { port: 8422 }", "    dashboard: { port: 8412 }", "used by relay or publish"),
        ("    dashboard: { port: 8422 }", "    dashboard: { port: 8421 }", "used twice"),
        ("    code: KB", "    code: KA", "used twice"),
        ("    code: KB", "    code: kb", "2 to 4 capital"),
        ("    user: kunde-b", "    user: root", "system user"),
        ("    folder: /home/kunde-b/workspace", "    folder: home/kunde-b", "full path"),
        ("    folder: /home/kunde-b/workspace", "    folder: /home/../etc", "without .."),
        (
            "    group: kunde-x\n    addons: [dashboard, usage]",
            "    group: other\n    addons: [dashboard, usage]",
            "is not under groups",
        ),
        ("item: model-key-kunde-b, ", "", "needs 'item'"),
        ("apps: kiri\n", "apps: docker\n", "kiri"),
        (
            "    publish: { host: publish.kunde-x.example }",
            "    publish: { host: relay.kunde-x.example }",
            "two different host names",
        ),
        (
            'put: [/usr/local/bin/orch-store-proton-pass, put, "{name}"]',
            "put: [/usr/local/bin/orch-store-proton-pass]",
            "{name}",
        ),
    ],
)
def test_refusals(sample_text, old, new, words):
    assert old in sample_text
    assert words in refused(sample_text.replace(old, new, 1))


def test_one_server_only(sample_text):
    text = sample_text.replace("servers:\n", "servers:\n  - name: other\n    roles: [relay]\n    private_if: wt0\n"
                               "    relay: { host: relay.other.example }\n")  # fmt: skip
    assert "one server per file" in refused(text)


def test_role_needs_release(sample_text):
    start = sample_text.index("  kiri:\n")
    end = sample_text.index("store:")
    assert "releases.kiri" in refused(sample_text[:start] + "\n" + sample_text[end:])


def test_publish_needs_kiri_even_without_apps(sample_text):
    """Setup installs Kiri for every publish server (found on a harness VM: apps none and no releases.kiri passed
    the file check, then setup stopped with KeyError: 'kiri')."""
    start = sample_text.index("  kiri:\n")
    end = sample_text.index("store:")
    text = (sample_text[:start] + "\n" + sample_text[end:]).replace("    apps: kiri\n", "    apps: none\n")
    assert "role publish" in refused(text) and "releases.kiri" in refused(text)


def test_secret_check_runs_first(sample_text):
    seen = []

    def check(text):
        seen.append(text)
        raise Refused("secret")

    with pytest.raises(Refused, match="secret"):
        parse(sample_text, secret_check=check)
    assert seen == [sample_text]


def test_sample_file_on_disk():
    assert load(SAMPLE).install == "kunde-x"


@pytest.mark.parametrize("extra", ["x-a: &one 1\nx-b: *one\n", "x-base: { a: 1 }\nx-c:\n  <<: { a: 2 }\n"])
def test_anchors_and_merge_keys_are_refused(sample_text, extra):
    assert "does not use &, * or <<" in refused(sample_text + extra)


def test_list_as_a_name_is_refused(sample_text):
    assert "must be a word" in refused(sample_text + "? [a, b]\n: 1\n")


@pytest.mark.parametrize(
    ("folder", "words"),
    [
        ("/home/kunde-b/workspace/", "/ at the end"),
        ("/home/kunde-b/./workspace", "without .."),
        ("/", "full path"),
        ("//home/kunde-b/workspace", "without .."),
        ("/home/kunde-a/workspace/inner", "inside the folder of kunde-a"),
    ],
)
def test_folder_rules(sample_text, folder, words):
    assert words in refused(
        sample_text.replace("    folder: /home/kunde-b/workspace", f"    folder: {folder}")
    )


def test_store_program_needs_full_path(sample_text):
    text = sample_text.replace(
        "get: [/usr/local/bin/orch-store-proton-pass,", "get: [orch-store-proton-pass,"
    )
    assert "full path" in refused(text)


def test_a_first_sign_in_needs_the_firewall(sample_text, tmp_path):
    text = sample_text.replace("firewall: { enabled: true,", "firewall: { enabled: false,")
    text = text.replace("apps: kiri", "apps: none")  # apps need the firewall too (own test)
    assert "enabled: false" in text and "bootstrap:" in text
    f = tmp_path / "fleet.yaml"
    f.write_text(text)
    with pytest.raises(Refused, match="first sign-in needs the firewall on"):
        load(f, lambda t: None)


def test_apps_need_the_firewall(sample_text, tmp_path):
    """The firewall keeps apps apart: with it off, setup's isolation check could only fail at the end."""
    text = sample_text.replace("firewall: { enabled: true,", "firewall: { enabled: false,")
    assert "apps: kiri" in text
    assert "apps: kiri needs the firewall on" in refused(text)
    assert "needs the firewall on (it keeps apps" not in refused(text.replace("apps: kiri", "apps: none"))


def test_a_model_key_needs_the_helper_tool(sample_text):
    """Without a helper tool no workspace can take its key (ORCH-4567): the file names the one fleet installs."""
    start = sample_text.index("  helper_tool:")
    end = sample_text.index("store:")
    text = sample_text[:start] + "\n" + sample_text[end:]
    assert "releases needs 'helper_tool'" in refused(text)
    no_keys = text.replace("source: api, item: model-key-kunde-a, ", "source: subscription, ").replace(
        "source: api, item: model-key-kunde-b, ", "source: subscription, "
    )
    assert "helper_tool" not in refused(no_keys + "\nnope: 1\n")
