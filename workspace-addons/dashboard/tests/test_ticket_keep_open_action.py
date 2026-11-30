"""ORCH-2581: Keep open / Stop keeping open in a ticket's menu builds orch ticket edit --keep-open."""

import pytest

from orch_dashboard import actions


@pytest.mark.parametrize(("value", "flag"), [(True, "--keep-open=yes"), (False, "--keep-open=no")])
def test_menu_builds_the_edit(value, flag):
    argv = actions.build_argv("ticket.edit", {"ticket": "t_abcdef", "kept_open": value, "if_revision": 3})
    assert flag in argv
    assert "--if-revision=3" in argv


@pytest.mark.parametrize("bad", ["yes", "", None, 1, 0])
def test_only_true_or_false(bad):
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.edit", {"ticket": "t_abcdef", "kept_open": bad})


def test_a_repeating_ticket_carries_its_repeat_for_the_page():
    from orch_dashboard import data

    t = {
        "id": "t_abcdef",
        "ext": {"automation": {"recurring": True, "cron": "0 9 * * *", "paused": False, "acted": []}},
    }
    data._mark_repeat(t)
    assert t["repeat"] == {"cron": "0 9 * * *", "paused": False}
    plain = {"id": "t_abcdef", "repeat": {"cron": "stale"}}
    data._mark_repeat(plain)  # a ticket that stopped repeating loses it
    assert "repeat" not in plain
