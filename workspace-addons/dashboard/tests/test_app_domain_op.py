"""ORCH-3269: an app's own domain from the dashboard runs the same `orch publish domain` the terminal uses; the
answer (the app with its DNS entries and state) goes back to the page. Only the signed-in person may change it."""

import json
import subprocess

import pytest

from orch_dashboard import actions

APP = {"name": "shop", "domain": {"host": "shop.example.com", "status": "waiting", "records": []}}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    seen = {}

    def run(argv, **kw):
        seen.update(argv=argv, kw=kw)
        return subprocess.CompletedProcess(argv, 0, json.dumps(APP), "")

    monkeypatch.setattr(actions, "_run", run)
    monkeypatch.setattr(actions, "publish_connected", lambda *a: True)
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    return seen


def _publish_words(argv):
    i = argv.index("publish")
    return argv[i : argv.index("--by")]


@pytest.mark.parametrize(
    "op, args, words",
    [
        ("app.domain.set", {"name": "shop", "domain": " shop.example.com "}, ["shop.example.com"]),
        ("app.domain.check", {"name": "shop"}, ["--check"]),
        ("app.domain.remove", {"name": "shop"}, ["--remove"]),
    ],
)
def test_the_same_command_as_the_terminal(ws, fake, op, args, words):
    code, text, out = actions.run_op(ws, "orch", op, args, session=True)
    assert (code, text, out) == (200, "", APP)
    assert _publish_words(fake["argv"]) == ["publish", "domain", "shop", *words]
    assert f'"op": "{op}"' in (ws / ".orch/run/dashboard/actions.log").read_text()


@pytest.mark.parametrize(
    "args",
    [
        {"name": "shop", "domain": "--remove"},  # never a flag
        {"name": "shop", "domain": "https://shop.example.com"},
        {"name": "shop", "domain": "shop.example.com/x"},
        {"name": "shop", "domain": ""},
        {"name": "shop", "domain": 3},
        {"name": "Shop!", "domain": "shop.example.com"},
        {"name": "shop", "domain": "shop.example.com", "extra": 1},
    ],
)
def test_bad_input_runs_nothing(ws, fake, args):
    with pytest.raises(actions.BadRequest):
        actions.run_op(ws, "orch", "app.domain.set", args, session=True)
    assert fake == {}


def test_watch_only_runs_nothing(tmp_path, fake):
    from orch.pagesession import SELF

    for op, args in (
        ("app.domain.set", {"name": "shop", "domain": "shop.example.com"}),
        ("app.domain.check", {"name": "shop"}),
        ("app.domain.remove", {"name": "shop"}),
    ):
        with pytest.raises(actions.NeedsPerson):
            actions.run_op(tmp_path, SELF, op, args)
    assert fake == {}
