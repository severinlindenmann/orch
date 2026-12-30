"""ORCH-6708: published apps run sandboxed, so browser storage does not work. Check and deploy say so."""

from conftest import turn_on

from orch import publish


def _app(folder, script):
    folder.mkdir()
    (folder / "app.toml").write_text('name = "tracker"\nstack = "static"\n', encoding="utf-8")
    (folder / "index.html").write_text('<script src="save.js"></script>', encoding="utf-8")
    (folder / "save.js").write_text(script, encoding="utf-8")
    return folder


def test_the_check_warns_about_browser_storage(proj, run):
    turn_on(proj, "publish")
    folder = _app(proj / "tracker", "localStorage.setItem('a', '1');")
    assert publish.check(proj, folder)["browser_storage"] == ["save.js"]
    code, out, err = run("publish", "check", str(folder))
    assert code == 0, err
    assert "save.js" in out and "app's server" in out


def test_an_app_without_browser_storage_gets_no_warning(proj, run):
    turn_on(proj, "publish")
    folder = _app(proj / "tracker", "fetch('api/kv'); const myLocalStorageName = 1;")
    assert "browser_storage" not in publish.check(proj, folder)
    code, out, err = run("publish", "check", str(folder))
    assert code == 0, err
    assert "browser storage" not in out


def test_every_kind_of_browser_storage_is_found(proj):
    for i, script in enumerate(
        ("sessionStorage.x = 1", "indexedDB.open('a')", "document.cookie = 'a=1'", "window.localStorage['a']")
    ):
        assert publish.check(proj, _app(proj / f"a{i}", script))["browser_storage"] == ["save.js"], script
