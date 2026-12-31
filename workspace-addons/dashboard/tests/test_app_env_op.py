"""ORCH-2590: a published app's own variables from the dashboard. A value goes on stdin only to the same
`orch publish env set <app> NAME` the terminal uses: never in the argv, the audit line, the answer or a log.
Only the signed-in person may set or remove one; the page reads names, never values."""

import json
import subprocess

import pytest

from orch_dashboard import actions, data

SECRET = "sk-live-dash-Zq8VALUE"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    seen = {}

    def run(argv, **kw):
        seen.update(argv=argv, kw=kw)
        return seen.get("answer") or subprocess.CompletedProcess(
            argv,
            0,
            json.dumps({"name": "shop", "vars": [{"name": "TOKEN", "set_at": "t"}], "status": "running"}),
            "",
        )

    monkeypatch.setattr(actions, "_run", run)
    monkeypatch.setattr(actions, "publish_connected", lambda *a: True)
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    return seen


def test_the_value_goes_on_stdin_only(ws, fake, capsys):
    tmp_path = ws
    code, text, out = actions.run_op(
        tmp_path, "orch", "app.env.set", {"name": "shop", "var": "TOKEN", "value": SECRET}, session=True
    )
    assert (code, text) == (200, "")
    assert out == {"name": "shop", "vars": [{"name": "TOKEN", "set_at": "t"}]}
    i = fake["argv"].index("publish")
    assert fake["argv"][i : i + 5] == ["publish", "env", "set", "shop", "TOKEN"]
    assert SECRET not in json.dumps(fake["argv"]) and fake["kw"]["input"] == SECRET
    log = (tmp_path / ".orch/run/dashboard/actions.log").read_text()
    assert SECRET not in log and '"var": "TOKEN"' in log and '"op": "app.env.set"' in log
    cap = capsys.readouterr()
    assert SECRET not in cap.out + cap.err


def test_a_start_that_failed_is_an_error_line(ws, fake):
    """ORCH-5665: Start / Restart answered with status "failed" (the app did not pass its health check) is an
    error line with the next step; the page toasted '<app> started.' for it. A start that worked stays ok."""
    fake["answer"] = subprocess.CompletedProcess([], 0, json.dumps({"name": "shop", "status": "failed"}), "")
    code, text, out = actions.run_op(ws, "orch", "app.restart", {"name": "shop"}, session=True)
    assert (code, out) == (422, None)
    assert text.startswith("shop did not start and is not running now.")
    assert "start shop again" in text and "Its log shows when" in text
    assert '"op": "app.restart"' in (ws / ".orch/run/dashboard/actions.log").read_text()
    for status in ("running", "stopped"):
        fake["answer"] = subprocess.CompletedProcess(
            [], 0, json.dumps({"name": "shop", "status": status}), ""
        )
        assert actions.run_op(ws, "orch", "app.restart", {"name": "shop"}, session=True)[0] == 200
    fake["answer"] = subprocess.CompletedProcess([], 0, json.dumps({"name": "shop", "status": "failed"}), "")
    assert actions.run_op(ws, "orch", "app.stop", {"name": "shop"}, session=True)[0] == 200


def test_watch_only_runs_nothing(tmp_path, fake):
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(tmp_path, "orch", "app.env.set", {"name": "shop", "var": "TOKEN", "value": SECRET})
    from orch.pagesession import SELF

    with pytest.raises(actions.NeedsPerson):
        actions.run_op(tmp_path, SELF, "app.env.unset", {"name": "shop", "var": "TOKEN"})
    assert fake == {}


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"name": "shop", "var": "TOKEN"},
        {"name": "shop", "var": "TOKEN", "value": ""},
        {"name": "shop", "var": "TOKEN", "value": 5},
        {"name": "shop", "var": "TOKEN", "value": "x" * 9000},
        {"name": "shop", "var": "TOKEN", "value": "a\x00b"},
        {"name": "shop", "var": "TOKEN", "value": "l1\nl2"},
        {"name": "shop", "var": "token", "value": "x"},
        {"name": "shop", "var": "-x", "value": "x"},
        {"name": "shop", "var": "A=B", "value": "x"},
        {"name": "../x", "var": "TOKEN", "value": "x"},
        {"name": "shop", "var": "TOKEN", "value": "x", "extra": 1},
    ],
)
def test_bad_input_is_refused_before_anything_runs(tmp_path, fake, args):
    with pytest.raises(actions.BadRequest) as e:
        actions.run_op(tmp_path, "orch", "app.env.set", args, session=True)
    assert fake == {}
    assert "l1" not in str(e.value) and "a\x00b" not in str(e.value)


def test_publish_not_set_up_is_refused(tmp_path, fake, monkeypatch):
    monkeypatch.setattr(actions, "publish_connected", lambda *a: False)
    with pytest.raises(actions.BadRequest, match="Sharing is not set up here."):
        actions.run_op(
            tmp_path, "orch", "app.env.set", {"name": "shop", "var": "T", "value": "x"}, session=True
        )
    with pytest.raises(actions.BadRequest, match="Sharing is not set up here."):
        actions.run_op(tmp_path, "orch", "app.env.unset", {"name": "shop", "var": "T"}, session=True)
    assert fake == {}


def test_a_refusal_never_echoes_the_value(ws, fake):
    tmp_path = ws
    err = "TOKEN is set by orch itself and cannot be changed."
    fake["answer"] = subprocess.CompletedProcess([], 1, json.dumps({"error": err}), "")
    code, text, out = actions.run_op(
        tmp_path, "orch", "app.env.set", {"name": "shop", "var": "TOKEN", "value": SECRET}, session=True
    )
    assert (code, text, out) == (422, err, None)
    assert not (tmp_path / ".orch/run/dashboard/actions.log").exists()


@pytest.mark.parametrize(
    ("op", "args", "starts"),
    [
        (
            "app.env.set",
            {"name": "shop", "var": "TOKEN", "value": SECRET},
            "TOKEN is saved, but shop did not",
        ),
        ("app.env.unset", {"name": "shop", "var": "TOKEN"}, "TOKEN is removed, but shop did not"),
    ],
)
def test_an_app_that_did_not_start_is_an_error_line(ws, fake, op, args, starts):
    """ORCH-5610: the sharing server answers status "failed" when the app does not pass its health check with
    the new variables. The page gets an error line (what happened, what to do, where its log shows), never an
    ok answer it would toast as 'restarted and uses it now'. The change itself happened, so it is in the log."""
    fake["answer"] = subprocess.CompletedProcess(
        [], 0, json.dumps({"name": "shop", "vars": [], "status": "failed"}), ""
    )
    code, text, out = actions.run_op(ws, "orch", op, args, session=True)
    assert (code, out) == (422, None)
    assert text.startswith(starts) and "is not running now" in text
    assert "start shop again" in text and "Its log shows when" in text
    assert "restarted" not in text and SECRET not in text
    assert f'"op": "{op}"' in (ws / ".orch/run/dashboard/actions.log").read_text()


def test_a_stopped_app_stays_an_ok_answer(ws, fake):
    for op, args in (
        ("app.env.set", {"name": "shop", "var": "TOKEN", "value": SECRET}),
        ("app.env.unset", {"name": "shop", "var": "TOKEN"}),
    ):
        fake["answer"] = subprocess.CompletedProcess(
            [], 0, json.dumps({"name": "shop", "vars": [], "status": "stopped"}), ""
        )
        assert actions.run_op(ws, "orch", op, args, session=True)[0] == 200


def test_unset_command_and_validation():
    common = ["--by", actions.actor(), "--json"]
    assert actions.build_argv("app.env.unset", {"name": "shop", "var": "TOKEN"}) == [
        "publish",
        "env",
        "unset",
        "shop",
        "TOKEN",
        *common,
    ]
    for args in [
        {"name": "shop"},
        {"name": "shop", "var": "x y"},
        {"name": "shop", "var": "T", "value": "v"},
    ]:
        with pytest.raises(actions.BadRequest):
            actions.build_argv("app.env.unset", args)


def test_the_page_reads_names_only(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "publish_connected", lambda *a: True)
    calls = []

    def fake_run(orch_bin, args, root, timeout=5.0):
        calls.append(args)
        return {
            "name": "shop",
            "vars": [
                {"name": "TOKEN", "set_at": "2026-12-01T10:00:00Z", "value": SECRET},
                {"name": "bad name"},
            ],
        }

    monkeypatch.setattr(data, "run_orch", fake_run)
    out = data.load_app_env(tmp_path, "orch", "shop")
    assert out == {"vars": [{"name": "TOKEN", "set_at": "2026-12-01T10:00:00Z"}]}
    assert SECRET not in json.dumps(out)
    assert calls == [["publish", "env", "list", "shop", "--json"]]
    assert data.load_app_env(tmp_path, "orch", "../x")["vars"] == []
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: None)
    assert data.load_app_env(tmp_path, "orch", "shop") == {"vars": [], "unreachable": True}
    monkeypatch.setattr(data, "publish_connected", lambda *a: False)
    assert data.load_app_env(tmp_path, "orch", "shop") == {"vars": [], "unreachable": True}


def test_the_settings_window_has_the_variables():
    """The app's Settings: names listed, a password field for the value (never filled from the server), Add or
    Replace, Remove behind a confirm; the value is cleared once saved."""
    from tests import webjs

    src = webjs.all_js()
    part = src[src.index("function appVariables(") : src.index("const SHARE_PIECE")]
    for text in (
        "type:'password', autocomplete:'new-password'",
        "fetch('/api/app-env?name=' + encodeURIComponent(app.name)",
        "act('app.env.set', {name:app.name, var:name, value})",
        "act('app.env.unset', {name:app.name, var:name})",
        "nameIn.value = ''; valueIn.value = '';",
        "if (!result.ok) { fail(result.text || 'That did not work. Try again.'); await load(); return; }",
        "settingsConfirm('Remove ' + name",
        "'No variables yet.'",
    ):
        assert text in part, text
    assert "valueIn.value = v" not in part and ".value = data" not in part
    assert "appVariables(app, d, down)" in src
