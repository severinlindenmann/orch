"""ORCH-4223 (Spaces 2): the page state names the open spaces (id, name, icon), so the Tickets page can hide their
tickets behind its Show menu and put a small Space chip after each such title. A finished space comes marked
finished (ORCH-4412: its questions still wait in its own Review); the pages leave it out of the Tickets list rule."""

from __future__ import annotations

from orch import spaces

from orch_dashboard import data


def test_spaces_with_name_and_icon_finished_ones_marked(tmp_path):
    (tmp_path / ".orch").mkdir()
    trip = spaces.create(tmp_path, "World Trip 2026", "human:Severin", icon="🌏")
    fern = spaces.create(tmp_path, "Fernscout Mini", "human:Severin")
    spaces.finish(tmp_path, fern["id"], "human:Severin")
    got = sorted(data.load_spaces(tmp_path), key=lambda s: s["name"])  # both made in the same second
    assert got == [
        {"id": fern["id"], "name": "Fernscout Mini", "icon": "", "finished": True},
        {"id": trip["id"], "name": "World Trip 2026", "icon": "🌏"},
    ]


def test_no_spaces_folder_is_an_empty_list(tmp_path):
    (tmp_path / ".orch").mkdir()
    assert data.load_spaces(tmp_path) == []


def test_one_space_says_its_helper_limit_and_the_places_taken(tmp_path):
    """ORCH-4502: the Run now box forecasts who starts at once from the space's own limit (a setting)."""
    (tmp_path / ".orch").mkdir()
    trip = spaces.create(tmp_path, "World Trip 2026", "human:Severin")
    assert data.load_space(tmp_path, trip["id"])["places"] == {"max": 3, "held": 0}
