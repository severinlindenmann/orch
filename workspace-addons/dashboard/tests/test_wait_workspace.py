"""ORCH-5470: a ticket that waits on a ticket of another workspace carries that workspace's name for the page."""

import json

from orch_dashboard import data


def _ws(root, *rows):
    p = root / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"workspaces": [{"id": i, "name": n} for i, n in rows]}), encoding="utf-8")


def _waiting(**on):
    return {"id": "t_new061", "status": "waiting", "waiting_on": {"kind": "ticket", "ref": "ORCH-12", **on}}


def test_the_row_names_the_other_workspace(tmp_path):
    _ws(tmp_path, ("ws_marketing1", "Marketing\n team"), ("ws_contoso001", "Contoso"))
    t = _waiting(on="review", workspace="ws_marketing1")
    data._mark_wait_workspace(tmp_path, t)
    assert t["wait_workspace"] == "Marketing team"  # a name from the relay is data: one cleaned line


def test_no_name_for_a_wait_here_an_unknown_workspace_or_a_wait_that_is_gone(tmp_path):
    _ws(tmp_path, ("ws_marketing1", "Marketing"))
    here = _waiting(on="review")
    data._mark_wait_workspace(tmp_path, here)
    assert "wait_workspace" not in here
    unknown = _waiting(on="review", workspace="ws_gone00001")
    data._mark_wait_workspace(tmp_path, unknown)  # never the bare id: the page says "another workspace"
    assert "wait_workspace" not in unknown
    for gone in (
        {"waiting_on": None},
        {"waiting_on": "odd"},
        {"waiting_on": {"kind": "time", "workspace": "ws_marketing1"}},
    ):
        t = {"id": "t_new061", "wait_workspace": "stale", **gone}
        data._mark_wait_workspace(tmp_path, t)
        assert "wait_workspace" not in t


def test_no_list_of_workspaces_is_no_error(tmp_path):
    t = _waiting(on="done", workspace="ws_marketing1")
    data._mark_wait_workspace(tmp_path, t)
    assert "wait_workspace" not in t
