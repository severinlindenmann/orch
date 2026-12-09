"""ORCH-3484 (owner picked draft C): pin shared files and apps on the Publish page; the page in groups
(Pinned, Ending soon, Shared this week, Everything else) with a search, tested with 100 files and 50 apps."""

import datetime as dt
import json

import pytest

from orch import publish
from orch.errors import Refused

NOW = dt.datetime.now(dt.UTC)


def iso(days: float) -> str:
    return (NOW + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def lists(v):
    return [b for b in v["blocks"] if b.get("type") == "list"]


def groups(v) -> dict:
    """title -> all its rows (a group's pages joined)."""
    out: dict = {}
    for b in lists(v):
        out.setdefault(b["title"], []).extend(b["items"])
    return out


def ops(row):
    return [a["action"]["op"] for a in row["actions"]]


def fake(monkeypatch, files, apps):
    monkeypatch.setattr(publish.net, "load_service", lambda *a: {})
    monkeypatch.setattr(
        publish, "list_all", lambda *a, **k: publish._mark_pinned(a[0], {"files": files, "apps": apps})
    )


def many(n_files=100, n_apps=50, note="A note"):
    files = [
        {
            "id": f"f_{i:05d}x",
            "name": f"file-{i}.pdf",
            "note": note,
            "shared_at": iso(-(i % 30) - 0.1),
            "expires_at": [None, iso(1.5), iso(20)][i % 3],
        }
        for i in range(n_files)
    ]
    apps = [
        {
            "name": f"app-{i}",
            "stack": "python",
            "status": "running" if i % 2 else "stopped",
            "updated_at": iso(-(i % 20) - 0.1),
            "expires_at": None,
            "reach": "public" if i % 10 == 0 else "private",
            "auth": True,
        }
        for i in range(n_apps)
    ]
    return files, apps


# ---- pins: kept on this computer, no server call --------------------------------------------------


def test_pin_unpin_and_pins_keep_the_order_and_are_safe_to_repeat(proj):
    assert publish.pins(proj) == []
    first = publish.pin(proj, "f_abc123")
    assert first["changed"] and first["kind"] == "file" and first["pinned"]
    assert publish.pin(proj, "travel-budget")["kind"] == "app"
    assert not publish.pin(proj, "f_abc123")["changed"]  # pinned already
    assert [(p["kind"], p["id"]) for p in publish.pins(proj)] == [
        ("file", "f_abc123"),
        ("app", "travel-budget"),
    ]
    assert publish.pin(proj, "f_abc123", on=False)["changed"]
    assert not publish.pin(proj, "f_abc123", on=False)["changed"]  # not pinned any more: fine
    assert [p["id"] for p in publish.pins(proj)] == ["travel-budget"]


def test_pins_have_a_limit_and_unpin_still_works_at_it(proj, monkeypatch):
    monkeypatch.setattr(publish, "MAX_PINS", 3)
    for i in range(3):
        publish.pin(proj, f"f_lim{i}")
    with pytest.raises(Refused, match="Unpin one first"):
        publish.pin(proj, "f_lim9")
    assert not publish.pin(proj, "f_lim0")["changed"]  # pinned already: no refusal
    assert publish.pin(proj, "f_lim0", on=False)["changed"]
    assert publish.pin(proj, "f_lim9")["changed"]


def test_pin_refuses_what_is_not_a_file_id_or_app_name(proj):
    for bad in ("", "../x", "F_ABC", "a", "x" * 41, "f_"):
        with pytest.raises(Refused):
            publish.pin(proj, bad)


def test_pins_survive_a_broken_or_odd_file(proj):
    path = publish._pins_path(proj)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '{"pins": [{"kind": "file", "id": "f_ok1"}, {"kind": "file", "id": "../bad"}, 7, '
        '{"kind": "app", "id": "ok-app"}, {"kind": "file", "id": "f_ok1"}]}'
    )
    assert [p["id"] for p in publish.pins(proj)] == ["f_ok1", "ok-app"]  # bad and repeated rows dropped
    path.write_text("not json")
    assert publish.pins(proj) == []


def test_the_cli_pins_without_a_publish_server(proj, run):
    assert run("init")[0] == 0
    assert run("addon", "add", "publish", "--yes")[0] == 0
    code, out, err = run("publish", "pin", "f_abc123")
    assert code == 0 and "Pinned the file f_abc123" in out and "not in this computer's list yet" in out, err
    code, out, _ = run("publish", "pins", "--json")
    assert code == 0 and json.loads(out)["pins"][0]["id"] == "f_abc123"
    code, out, _ = run("publish", "unpin", "f_abc123")
    assert code == 0 and out.startswith("Unpinned the file f_abc123")
    code, out, _ = run("publish", "pins")
    assert "Nothing pinned" in out
    assert run("publish", "pin", "../etc")[0] == 2


def test_list_marks_pinned_rows_and_a_confirmed_delete_unpins(proj, monkeypatch):
    monkeypatch.setattr(publish, "_all_files", lambda *a, **k: [{"id": "f_one1", "name": "a.pdf", "size": 1}])
    monkeypatch.setattr(publish, "_api", lambda *a, **k: [{"name": "my-app", "status": "running"}])
    publish.pin(proj, "f_one1")
    publish.pin(proj, "my-app")
    r = publish.list_all(proj)
    assert r["files"][0]["pinned"] is True and r["apps"][0]["pinned"] is True
    publish.delete(proj, "f_one1")
    publish.delete(proj, "my-app")
    assert publish.pins(proj) == []


# ---- the page: groups, search, fold, sort --------------------------------------------------


def test_150_items_stand_once_each_in_the_first_group_that_fits(proj, monkeypatch):
    files, apps = many()
    publish.pin(proj, "f_00004x")
    publish.pin(proj, "app-3")
    fake(monkeypatch, files, apps)
    v = publish.view(proj)
    g = groups(v)
    assert list(g) == ["Pinned", "Ending soon", "Shared this week", "Everything else"]
    assert sum(len(rows) for rows in g.values()) == 150
    titles = [r["title"] for rows in g.values() for r in rows]
    assert len(titles) == len(set(titles))  # every item once
    assert [r["title"] for r in g["Pinned"]] == ["file-4.pdf", "app-3"]  # pin order
    assert all("unpin" in " ".join(ops(r)) for r in g["Pinned"])
    assert all(
        r["chips"][-1]["label"] in ("Ends today", "Ends tomorrow") or r["chips"][-1]["tone"] == "warn"
        for r in g["Ending soon"]
        if "chips" in r
    )
    first = {b["title"]: b for b in reversed(lists(v))}  # the first page of each group carries its settings
    assert first["Ending soon"]["fold"] == 6 and first["Everything else"]["fold"] == 0
    assert first["Everything else"]["sort"] is True and first["Everything else"]["count"] == len(
        g["Everything else"]
    )
    assert all(len(b["items"]) <= 50 for b in lists(v))
    assert v["find"]["filters"] == [{"label": "Files", "tag": "file"}, {"label": "Apps", "tag": "app"}]
    assert {r["tag"] for rows in g.values() for r in rows} == {"file", "app"}


def test_rows_keep_every_fact_and_action_and_stop_sharing_is_in_the_menu_last(proj, monkeypatch):
    files, apps = many(3, 3)
    fake(monkeypatch, files, apps)
    rows = [r for rows in groups(publish.view(proj)).values() for r in rows]
    f = next(r for r in rows if r["tag"] == "file")
    assert ops(f) == ["link.copy", "link.extend", "link.pin", "link.stop"]
    assert f["actions"][-1]["tone"] == "bad"
    assert [d["label"] for d in f["detail"]] == ["Note", "Shared", "End"]
    running = next(r for r in rows if r["title"] == "app-1")
    stopped = next(r for r in rows if r["title"] == "app-0")
    assert ops(running) == ["app.copy", "app.open", "app.settings", "app.pin"]
    assert "app.open" not in ops(stopped)
    assert stopped["chips"][0] == {
        "label": "Anyone with the link",
        "tone": "warn",
    }  # open to anyone stands out
    assert [d["label"] for d in running["detail"]] == ["Kind", "Published", "State", "Who can open it", "End"]
    assert running["subtitle"].startswith("Running · Python app · Published")
    assert all(r["when"]["at"].endswith("Z") for r in rows)


def test_with_nothing_pinned_the_page_says_where_pins_go(proj, monkeypatch):
    files, apps = many(2, 0)
    fake(monkeypatch, files, apps)
    first = lists(publish.view(proj))[0]
    assert (
        first["title"] == "Pinned"
        and first["items"] == []
        and first["empty"]["title"] == "Nothing pinned yet"
    )


def test_more_than_50_pins_are_pages_of_one_group(proj, monkeypatch):
    files, apps = many(60, 0)
    for f in files:
        publish.pin(proj, f["id"])
    fake(monkeypatch, files, apps)
    pinned = [b for b in lists(publish.view(proj)) if b["title"] == "Pinned"]
    assert (
        [len(b["items"]) for b in pinned] == [50, 10] and pinned[0]["count"] == 60 and pinned[0]["fold"] == 6
    )


def test_a_huge_list_stays_under_the_dashboard_limit_and_says_how_many_more(proj, monkeypatch):
    files, apps = many(600, 0, note="n" * 200)
    fake(monkeypatch, files, apps)
    v = publish.view(proj)
    size = len(json.dumps(v, ensure_ascii=False, separators=(",", ":")).encode())
    assert size <= publish.VIEW_BUDGET + 4096
    shown = sum(len(b["items"]) for b in lists(v))
    more = sum(b.get("more", 0) for b in lists(v))
    assert more > 0 and shown + more == 600  # nothing silently lost: the page says how many more


def test_offline_pins_still_show_from_the_record(proj, monkeypatch):
    monkeypatch.setattr(publish.net, "load_service", lambda *a: {})
    publish._remember(proj, "f_rec1", name="kept.pdf", shared_at=iso(-40))
    publish.pin(proj, "f_rec1")

    def down(*a, **k):
        e = Refused("publish could not be reached")
        e.status = None  # no answer at all (as net sets it), not a refusal
        raise e

    monkeypatch.setattr(publish, "_all_files", down)
    v = publish.view(proj)
    assert v["notice"] == publish.CANT_REACH
    assert groups(v)["Pinned"][0]["title"] == "kept.pdf"


def test_the_cli_view_json_is_compact_for_the_dashboard(proj, run, monkeypatch):
    assert run("init")[0] == 0
    assert run("addon", "add", "publish", "--yes")[0] == 0
    code, out, _ = run("publish", "view", "--json")
    assert code == 0 and "\n" not in out.strip() and json.loads(out)["schema"] == "orch.addon-view/1"
    code, out, _ = run("publish", "pins", "--json")
    assert "\n" in out.strip()  # other JSON answers stay readable
