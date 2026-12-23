"""ORCH-3484 (owner picked draft C): the pin ops and the view fields of the new Publish page."""

import copy
import json

import pytest
from jsonschema import Draft202012Validator

from orch_dashboard import actions
from orch_dashboard.views import check_view

from .conftest import CONTRACTS

SCHEMA = json.loads((CONTRACTS.parent / "addon-view.schema.json").read_text())
VALIDATOR = Draft202012Validator(SCHEMA)


def row(i, tag="file"):
    ident = {"id": f"f_{i:04d}a"} if tag == "file" else {"name": f"app-{i}"}
    kind = "link" if tag == "file" else "app"
    return {
        "title": f"{tag}-{i}",
        "subtitle": "No note",
        "meta": ["Kept"],
        "tag": tag,
        "icon": "file" if tag == "file" else "globe",
        "when": {"at": "2026-12-08T10:00:00Z", "ends": None},
        "detail": [{"label": "End", "value": "Kept until you delete it"}],
        "actions": [
            {"label": "Copy link", "action": {"op": f"{kind}.copy", "args": ident}},
            {"label": "Pin", "action": {"op": f"{kind}.pin", "args": ident}},
        ],
    }


def view():
    blocks = [
        {
            "type": "list",
            "title": "Pinned",
            "compact": True,
            "menu": True,
            "items": [row(1, "app")],
            "count": 1,
        },
        {
            "type": "list",
            "title": "Everything else",
            "compact": True,
            "menu": True,
            "fold": 0,
            "sort": True,
            "count": 55,
            "items": [row(i) for i in range(50)],
        },
        {
            "type": "list",
            "title": "Everything else",
            "compact": True,
            "menu": True,
            "items": [row(i) for i in range(50, 55)],
            "more": 3,
        },
    ] + [{"type": "footnote", "text": f"note {i}"} for i in range(20)]  # more than the old 20 blocks
    return {
        "schema": "orch.addon-view/1",
        "generated_at": "2026-12-08T10:00:00Z",
        "find": {
            "placeholder": "Find by name, note or ticket",
            "filters": [{"label": "Files", "tag": "file"}, {"label": "Apps", "tag": "app"}],
        },
        "blocks": blocks,
    }


def test_the_new_page_passes_the_schema_and_the_dashboard_keeps_every_new_field():
    v = view()
    assert not list(VALIDATOR.iter_errors(v))
    checked = check_view(copy.deepcopy(v))
    assert checked["find"] == v["find"]
    assert checked["blocks"][:3] == v["blocks"][:3]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda v: v["blocks"][1]["items"][0].update(tag="File"),
        lambda v: v["blocks"][1]["items"][0].update(icon="<svg>"),
        lambda v: v["blocks"][1]["items"][0].update(when={"at": "yesterday"}),
        lambda v: v["blocks"][1]["items"][0].update(when={"at": None, "extra": 1}),
        lambda v: v["blocks"][1].update(fold=51),
        lambda v: v["blocks"][1].update(menu="yes"),
        lambda v: v["blocks"][1].update(sort=1),
    ],
)
def test_bad_new_fields_fail_both_checks(mutate):
    v = view()
    mutate(v)
    assert list(VALIDATOR.iter_errors(v)), "the schema should refuse it"
    assert check_view(v) is None


@pytest.mark.parametrize(
    "find",
    [
        {"placeholder": "x", "filters": [{"label": "A", "tag": "a"}] * 5},
        {"placeholder": "<b>", "filters": []},
        {"placeholder": "x", "filters": [{"label": "A", "tag": "A"}]},
        {"placeholder": "x", "command": "rm"},
    ],
)
def test_a_bad_search_box_is_dropped_not_the_view(find):
    v = view()
    v["find"] = find
    assert list(VALIDATOR.iter_errors(v))
    checked = check_view(v)
    assert checked is not None and "find" not in checked


def test_pin_ops_run_orch_publish_pin_and_unpin_and_check_their_target():
    common = ["--by", actions.actor(), "--json"]
    assert actions.build_argv("link.pin", {"id": "f_abc123"}) == ["publish", "pin", "f_abc123", *common]
    assert actions.build_argv("link.unpin", {"id": "f_abc123"}) == ["publish", "unpin", "f_abc123", *common]
    assert actions.build_argv("app.pin", {"name": "travel-budget"}) == [
        "publish",
        "pin",
        "travel-budget",
        *common,
    ]
    assert actions.build_argv("app.unpin", {"name": "travel-budget"}) == [
        "publish",
        "unpin",
        "travel-budget",
        *common,
    ]
    for op, args in [
        ("link.pin", {"id": "travel-budget"}),
        ("link.pin", {"id": "f_a", "on": True}),
        ("app.pin", {"name": "f_../x"}),
        ("app.unpin", {"id": "f_abc"}),
        ("link.unpin", {}),
    ]:
        with pytest.raises(actions.BadRequest):
            actions.build_argv(op, args)


def test_pin_ops_need_the_page_session():
    for op in ("link.pin", "link.unpin", "app.pin", "app.unpin"):
        assert actions.needs_session(op)


@pytest.mark.parametrize("op", ["app.stop", "app.restart", "app.delete", "app.pin", "app.unpin", "app.set"])
def test_an_app_name_never_starts_with_a_dash(op, monkeypatch):
    """ORCH-4981: the CLI would read such a name as an option."""
    monkeypatch.setattr(actions, "_run", lambda *a, **k: pytest.fail("the CLI was called"))
    args = {"name": "--json", **({"reach": "private"} if op == "app.set" else {})}
    with pytest.raises(actions.BadRequest, match="not an app name"):
        actions.run_op(None, "orch", op, args, session=True)
