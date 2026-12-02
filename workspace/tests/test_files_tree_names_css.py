"""ORCH-2628: ticket titles in the Files tree must wrap at whole words, never one letter per line."""

from pathlib import Path

CSS = Path(__file__).resolve().parents[1] / "src/orch_ui/static/widgets.css"


def test_ticket_title_in_tree_keeps_room_and_wraps_at_words():
    rule = [ln for ln in CSS.read_text(encoding="utf-8").splitlines() if '[data-depth="2"] .nm{' in ln]
    assert len(rule) == 1
    assert "overflow-wrap:anywhere" not in rule[0]  # anywhere shrinks min-content to one letter
    assert "flex:1 1 10ch" in rule[0]  # a floor so the number and count wrap below instead
    node = [
        ln for ln in CSS.read_text(encoding="utf-8").splitlines() if '[data-depth="2"] .files-node{' in ln
    ]
    assert node and "flex-wrap:wrap" in node[0]
