"""v2 manifest keys: recommended, gitignore, runs_agents, requires, needs, [page], open-page rows."""

import json

import pytest
from test_addons import hello, install, make_addon, run, third_party, uv_calls  # noqa: F401

from orch import addons
from orch.errors import Refused


def _gi(proj):
    f = proj / ".gitignore"
    return f.read_text(encoding="utf-8") if f.exists() else ""


@pytest.mark.parametrize(
    "extra",
    [
        'gitignore = ["../x"]',
        'gitignore = ["/abs"]',
        'gitignore = ["a\\\\b"]',
        'gitignore = ["C:x"]',
        'gitignore = "x"',
        'recommended = "yes"',
        "needs = 1",
        'requires = ["Bad Name"]',
        'requires = ["a", "a"]',
        "[page]\npath = '/x'",  # page without background
        "[page]\npath = '/x'\nlive_session = false",  # only a page the dashboard draws needs no background
    ],
)
def test_bad_values_refused(tmp_path, extra):
    folder = make_addon(tmp_path, extra=extra)
    with pytest.raises(Refused):
        addons.folder_manifest(folder)


def test_page_needs_background_and_valid_path(tmp_path):
    ok = make_addon(tmp_path / "a", bg=True, extra='[page]\npath = "/notes"\nlabel = "Open notes"\n')
    # the extra table must come before [dashboard]; make_addon puts it right after background
    assert addons.folder_manifest(ok)["page"] == {"path": "/notes", "label": "Open notes"}
    for bad in ('path = "/x\\n"', 'path = "notes"', 'path = "/a/../b"', 'path = "//x"'):
        f = make_addon(tmp_path / bad.replace('"', "").replace("/", "_"), bg=True, extra=f"[page]\n{bad}\n")
        with pytest.raises(Refused):
            addons.folder_manifest(f)


def test_a_live_session_page_is_drawn_by_the_dashboard_and_needs_no_background(tmp_path):
    """ORCH-816: Focus has no server of its own; the dashboard draws the page of the live_session add-on."""
    m = addons.folder_manifest(make_addon(tmp_path, extra='[page]\npath = "/"\nlive_session = true\n'))
    assert m["background"] is False and m["page"]["live_session"] is True


def test_open_page_row_needs_page(tmp_path):
    def row(t):
        return t.replace('format = "text"', 'format = "open-page"')

    with pytest.raises(Refused):
        addons.folder_manifest(make_addon(tmp_path / "a", mutate=row))
    ok = make_addon(tmp_path / "b", bg=True, extra='[page]\npath = "/n"\n', mutate=row)
    assert addons.folder_manifest(ok)["ticket_view"][0]["format"] == "open-page"


def test_new_keys_default_and_reserved_names(tmp_path):
    m = addons.folder_manifest(make_addon(tmp_path))
    assert (m["recommended"], m["runs_agents"], m["needs"], m["gitignore"], m["requires"]) == (
        False,
        False,
        False,
        [],
        [],
    )
    for n in ("run", "needs", "agents"):
        assert n in addons.RESERVED


def test_reserved_names_are_the_same_list_in_the_contract():
    """addons.RESERVED says "same list as contracts/addon-manifest.schema.json": `counts` was reserved in the
    code only, so a manifest named counts passed the contract check and was refused by orch."""
    import json
    from pathlib import Path

    schema = json.loads(
        (Path(__file__).resolve().parents[2] / "contracts" / "addon-manifest.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert set(schema["properties"]["name"]["not"]["enum"]) == set(addons.RESERVED)


def test_gitignore_added_on_add_removed_on_remove(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    import subprocess

    (proj / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    ex = proj / ".git/info/exclude"
    folder = make_addon(tmp_path / "s", extra='gitignore = ["notes/cache/", "cache.tmp"]')
    eps = {}
    monkeypatch.setattr(addons, "_entry_points", lambda: dict(eps))
    import sys

    sys.path.insert(0, str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    eps["hello"] = "orch_hello"
    try:
        code, _, err = run("addon", "add", str(folder), "--yes")
        assert code == 0, err
        g = ex.read_text(encoding="utf-8")
        assert "# orch:begin addon-hello\n/notes/cache/\n/cache.tmp\n# orch:end addon-hello" in g
        assert _gi(proj) == "node_modules/\n"  # the team's .gitignore is never edited
        run("addon", "add", str(folder), "--yes")  # again: no duplicate block
        assert ex.read_text(encoding="utf-8").count("notes/cache/") == 1
        code, _, err = run("addon", "remove", "hello")
        assert code == 0, err
        assert "addon-hello" not in ex.read_text(encoding="utf-8")
    finally:
        sys.path.remove(str(folder / "src"))


def test_cache_left_by_a_removed_addon_stays_out_of_git(proj, run, tmp_path, monkeypatch, uv_calls):  # noqa: F811
    """ORCH-1873: remove without --purge drops the add-on's exclude block, but its cache under .orch/cache/
    stays on disk; the core ignore list keeps it out of `git status`."""
    import subprocess
    import sys

    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    folder = make_addon(tmp_path / "s", extra='gitignore = [".orch/cache/hello/"]')
    monkeypatch.setattr(addons, "_entry_points", lambda: {"hello": "orch_hello"})
    sys.path.insert(0, str(folder / "src"))
    monkeypatch.setenv("PYTHONPATH", str(folder / "src"))
    try:
        code, _, err = run("addon", "add", str(folder), "--yes")
        assert code == 0, err
        (proj / ".orch/cache/hello").mkdir(parents=True)
        (proj / ".orch/cache/hello/index.db").write_bytes(b"x")
        code, _, err = run("addon", "remove", "hello")
        assert code == 0, err
        st = subprocess.run(
            ["git", "status", "--porcelain", "-uall"], cwd=proj, capture_output=True, text=True
        ).stdout
        assert ".orch/cache" not in st, st
    finally:
        sys.path.remove(str(folder / "src"))


def test_requires_refuses_naming_the_missing_one(proj, run, tmp_path, uv_calls):  # noqa: F811
    folder = make_addon(tmp_path / "r", extra='requires = ["other"]')
    code, out, err = run("addon", "add", str(folder), "--yes")
    assert code == 2 and "other" in err and "orch addon add other" in err
    assert not (proj / ".orch" / "addons.json").exists()


def test_list_text_and_json_new_fields(proj, run, hello):  # noqa: F811
    install(run, hello)
    code, out, _ = run("addon", "list")
    line = next(x for x in out.splitlines() if "hello" in x)
    assert line == "  hello       on    From a folder  Says hello."  # ORCH-4319: where it comes from
    row = next(r for r in json.loads(run("addon", "list", "--json")[1]) if r["name"] == "hello")
    assert row["recommended"] is False and row["page"] is None and row["running"] is False


def test_exclude_block_is_idempotent_and_keeps_other_lines(proj):
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    ex = proj / ".git/info/exclude"
    ex.write_text("mine/\n", encoding="utf-8")
    addons._set_gitignore(proj, "hello", ["x/"])
    addons._set_gitignore(proj, "hello", ["x/"])
    assert ex.read_text(encoding="utf-8") == "mine/\n# orch:begin addon-hello\n/x/\n# orch:end addon-hello\n"
    addons._set_gitignore(proj, "hello", [])
    assert ex.read_text(encoding="utf-8") == "mine/\n"


def test_shipped_local_addons_are_recommended_and_server_ones_are_not():
    """`orch init --recommended` acts only on manifests that say so (dashboard, focus, monitor...)."""
    import tomllib
    from pathlib import Path

    base = Path(__file__).resolve().parents[2] / "workspace-addons"
    got = {}
    for f in sorted(base.glob("*/src/*/orch-addon.toml")):
        m = tomllib.loads(f.read_text(encoding="utf-8"))
        got[m["name"]] = m.get("recommended", False)
    assert got["dashboard"] and got["automation"] and got["focus"] and got["lessons"] and got["monitor"], got
    default = ("dashboard", "automation", "focus", "lessons", "monitor")
    assert not any(v for k, v in got.items() if k not in default), got


def test_dashboard_title_and_subtitle_are_optional_plain_text(tmp_path):
    """A page heading that differs from the nav label (Contacts), and one sentence."""

    def with_(extra):
        return lambda t: t.replace("order = 20\n", "order = 20\n" + extra)

    ok = addons.folder_manifest(
        make_addon(
            tmp_path / "a", mutate=with_('title = "Messages"\nsubtitle = "Send messages and files."\n')
        )
    )
    assert (
        ok["dashboard"]["title"] == "Messages" and ok["dashboard"]["subtitle"] == "Send messages and files."
    )
    assert "title" not in addons.folder_manifest(make_addon(tmp_path / "b"))["dashboard"]
    bads = ('title = "<b>x</b>"\n', 'title = ""\n', 'subtitle = "' + "x" * 121 + '"\n', "title = 3\n")
    for n, bad in enumerate(bads):
        with pytest.raises(Refused):
            addons.folder_manifest(make_addon(tmp_path / f"c{n}", mutate=with_(bad)))


def test_dashboard_place_is_nav_or_settings(tmp_path):
    """`place = "settings"` keeps the page out of the nav; the dashboard list carries it unchanged."""

    def with_(extra):
        return lambda t: t.replace("order = 20\n", "order = 20\n" + extra)

    ok = addons.folder_manifest(make_addon(tmp_path / "a", mutate=with_('place = "settings"\n')))
    assert ok["dashboard"]["place"] == "settings"
    assert (
        addons.folder_manifest(make_addon(tmp_path / "n", mutate=with_('place = "nav"\n')))["dashboard"][
            "place"
        ]
        == "nav"
    )
    for n, bad in enumerate(('place = "side"\n', "place = 3\n", 'place = ""\n')):
        with pytest.raises(Refused):
            addons.folder_manifest(make_addon(tmp_path / f"c{n}", mutate=with_(bad)))


def _finish_log(age_hours, *lines):
    from datetime import datetime, timedelta

    from orch import winfinish

    log = winfinish.log_path(addons.home())
    log.parent.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now() - timedelta(hours=age_hours):%Y-%m-%d %H:%M:%S}"
    log.write_text("".join(f"{stamp} {x}\n" for x in lines), encoding="utf-8")


IN_USE = (
    "RESULT fail: still in use after 120s: C:\\x\\orch-workspace. Nothing was changed. Run the command again."
)


def test_the_list_says_that_the_last_change_did_not_finish(proj, run):  # noqa: F811
    """On Windows adding ends in the background and says: check with orch addon list. When that failed the
    list only said "No add-ons are installed" (seen on a real Windows 11, ORCH-6570)."""
    _finish_log(0, "RESULT ok: orch updated", IN_USE)
    code, out, err = run("addon", "list")
    assert code == 0 and "did not finish" in err and "nothing was changed" in err and "C:" not in err
    code, out, err = run("addon", "list", "--json")
    assert code == 0 and isinstance(json.loads(out), list)


def test_the_list_is_quiet_after_a_change_that_worked_or_long_ago(proj, run):  # noqa: F811
    _finish_log(0, IN_USE, "RESULT ok: dashboard installed and turned on")
    assert "did not finish" not in run("addon", "list")[2]
    _finish_log(30, IN_USE)
    assert "did not finish" not in run("addon", "list")[2]
