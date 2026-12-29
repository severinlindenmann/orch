"""ORCH-6481: what only a person may do goes on working from the signed-in page, also for a page server that a
helper started: who is in a chat (issue 6850) and what is deleted for good (issue 6082) with a one-time grant, the
rest with the person's clean environment."""

import pytest

from orch_dashboard import actions

from .test_card_run import ws  # noqa: F401 - fixture: a workspace a guarded orch home pairs with

TID = "t_abcdef"


class _R:
    returncode, stdout, stderr = 0, "{}", ""


def _click(ws, monkeypatch, op, args):  # noqa: F811
    from orch.pagesession import SELF

    seen = {}
    monkeypatch.setattr(actions, "_run", lambda argv, **kw: seen.update(argv=argv, **kw) or _R())
    monkeypatch.setattr(actions, "_addon_is_on", lambda *a: True)
    with pytest.raises(actions.NeedsPerson):  # watch-only: nothing runs
        actions.run_op(ws, SELF, op, args)
    assert seen == {}
    assert actions.run_op(ws, SELF, op, args, session=True)[0] == 200
    return seen


def _has_grant(seen):
    from orch import renew

    assert renew.GRANT_ENV not in seen["env"] or not seen.get("pass_fds")  # a pipe where there is one
    return bool(seen["env"].get(renew.GRANT_ENV + "_FD") or seen["env"].get(renew.GRANT_ENV))


@pytest.mark.parametrize(
    "op, args",
    [
        ("group.add", {"ticket": TID, "workspace": "ws_hom0000001"}),
        ("group.remove", {"ticket": TID, "workspace": "ws_hom0000001"}),
        ("record.delete", {"ticket": TID}),
        ("mcp.ok", {"name": "wiki", "seen": "0" * 16}),
        ("addon.act", {"addon": "factory", "verb": "ask", "target": f"{TID}:s1:ws_hom0000001:0"}),
    ],
)
def test_the_click_goes_with_the_persons_grant(ws, monkeypatch, op, args):  # noqa: F811
    assert _has_grant(_click(ws, monkeypatch, op, args))


def test_another_add_on_button_gets_no_grant(ws, monkeypatch):  # noqa: F811
    args = {"addon": "factory", "verb": "idea", "target": TID}
    assert not _has_grant(_click(ws, monkeypatch, "addon.act", args))


def test_the_page_of_a_helpers_server_still_acts_as_the_person(ws, monkeypatch):  # noqa: F811
    from orch import config, tickets

    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_RUN", "r_helper1")
    seen = _click(ws, monkeypatch, "private.move", {})
    by = seen["argv"][seen["argv"].index("--by") + 1]
    for k in ("CLAUDECODE", "ORCH_RUN"):
        assert k not in seen["env"]
        monkeypatch.delenv(k)
    monkeypatch.setattr(tickets, "attended", lambda: False)
    config.person_only(by, "does this")  # what the command asks: no refusal
