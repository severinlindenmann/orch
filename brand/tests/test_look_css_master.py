"""The relay and publish admin portals draw the workspace look picker with the master parts (ORCH-2462).

The portals load the master tokens.css but not widgets.css, so their look.css takes over the master look picker rules
word for word. This keeps them equal to the master and keeps the picker script on those classes (before, the category
chips, colours and "Letter only" were bare grey browser buttons).
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MASTER = ROOT / "workspace" / "src" / "orch_ui" / "static" / "widgets.css"
SHEETS = [ROOT / "publish" / "web" / "look.css", ROOT / "relay" / "web" / "look.css"]


def _lk_lines(path):
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith(".lk-")]


@pytest.mark.parametrize("sheet", SHEETS, ids=lambda p: p.parent.parent.name)
def test_portal_look_css_takes_over_the_master_rules_word_for_word(sheet):
    master = set(_lk_lines(MASTER))
    taken = _lk_lines(sheet)
    assert taken, f"{sheet.name}: no master look picker rules"
    assert [line for line in taken if line not in master] == [], f"{sheet} differs from the master widgets.css"
    for cls in ("lk-chips", "lk-chip", "lk-grid", "lk-tile", "lk-swatches", "lk-sw", "lk-pv-row"):
        assert any(line.startswith("." + cls + "{") for line in taken), cls


@pytest.mark.parametrize("web", ["publish", "relay"])
def test_picker_uses_the_master_classes(web):
    js = (ROOT / web / "web" / "look.js").read_text(encoding="utf-8")
    for cls in ('"lk-chips"', '"lk-chip"', '"lk-grid"', '"lk-tile"', '"lk-swatches"', '"lk-sw"', '"lk-pv-row"'):
        assert cls in js, f"{web}/web/look.js does not use {cls}"
