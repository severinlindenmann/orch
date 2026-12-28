"""ORCH-6427: after `orch addon add` the first page showed nothing for minutes: the kept copy was refused and the
build measured 287,779 record files in line."""

import json
import os
import threading
import time

from orch import record

from orch_dashboard import data, state_cache


def test_a_build_never_waits_for_the_size_of_the_record(ws, monkeypatch):
    release = threading.Event()
    real, measured = record.record_sizes, []

    def huge(root):
        measured.append(root)  # other tests' workspaces may still be measured in this process
        assert release.wait(20)  # hundreds of thousands of files
        return real(root)

    monkeypatch.setattr(record, "record_sizes", huge)
    monkeypatch.setattr(data, "_DETAIL_WAIT", 0.0, raising=False)
    try:
        began = time.monotonic()
        first = data._recorded(ws)
        again = data._recorded(ws)
        assert time.monotonic() - began < 2.0, "the build waited for the measuring"
        assert first["detail_mb"] is None and again["detail_mb"] is None  # not known yet
    finally:
        release.set()
    until = time.monotonic() + 10
    while data._recorded(ws)["detail_mb"] is None and time.monotonic() < until:
        time.sleep(0.02)
    assert data._recorded(ws)["detail_mb"] == 0
    assert measured.count(ws) == 1  # three builds or more, one measuring


def _row(name, active):
    return {
        "name": name,
        "label": name.title(),
        "active": active,
        "installed": True,
        "dashboard": {"label": name.title(), "icon": min(data.ICONS)},
    }


def test_the_first_page_after_an_addon_add_shows_the_kept_copy_with_the_new_tabs(ws, monkeypatch):
    on = ws / ".orch" / "addons.json"
    on.write_text(json.dumps({"active": {"dashboard": {}}}), encoding="utf-8")
    old = {
        "tickets": [{"id": "t_old", "title": "From the last run"}],
        "rev": "old",
        "addons": [],
        "settings": {"addons": [], "available": []},
    }
    state_cache.write_saved(ws, old)
    # `orch addon add fleet`: the add-on files changed, the dashboard starts again
    on.write_text(json.dumps({"active": {"dashboard": {}, "fleet": {}}}), encoding="utf-8")

    real_run = data.run_orch

    def run_orch(orch_bin, args, root, *a, **kw):
        if args[:2] == ["addon", "list"]:
            return [_row("fleet", True)]
        return real_run(None, args, root, *a, **kw)

    monkeypatch.setattr(data, "run_orch", run_orch)
    release = threading.Event()

    def build(root, **kw):
        assert release.wait(20)  # the whole build of a big workspace
        return {"tickets": [], "rev": "new", "addons": []}

    monkeypatch.setattr(state_cache, "load_state", build)
    cache = state_cache.StateCache(ws, "orch")
    cache.expect_saved()
    warm = threading.Thread(target=cache.warm, daemon=True)
    warm.start()
    try:
        got = {}
        page = threading.Thread(target=lambda: got.update(state=cache.get()[0]), daemon=True)
        page.start()
        page.join(3.0)
        assert "state" in got, "the first page waited for the build"
        state = got["state"]
        assert [t["title"] for t in state["tickets"]] == ["From the last run"]
        assert [a["name"] for a in state["addons"]] == ["fleet"]
        assert [a["name"] for a in state["settings"]["addons"]] == ["fleet"]
        assert state["rev"] != "old"  # a page still holding the old copy takes the new tabs
    finally:
        release.set()
        warm.join(10)
        cache.close()


def test_a_reinstall_of_the_same_code_keeps_the_copy(tmp_path, monkeypatch):
    """`orch addon add` reinstalls orch: the same files with a new time must not cost the kept copy."""
    module = tmp_path / "data.py"
    module.write_text("SHAPE = 1\n", encoding="utf-8")
    monkeypatch.setattr(data, "__file__", str(module))
    before = state_cache._code_mark()
    os.utime(module, (1, 1))
    assert state_cache._code_mark() == before
    (tmp_path / "look.py").write_text("SHAPE = 2\n", encoding="utf-8")  # another module shapes the state too
    assert state_cache._code_mark() != before
