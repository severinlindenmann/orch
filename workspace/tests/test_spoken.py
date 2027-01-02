"""ORCH-7056: a helper is told that spoken words are a transcript; typed words stay as they are."""

from pathlib import Path

from orch import spoken


def test_a_transcript_says_so_once_and_typed_words_stay_as_they_are():
    said = {"voice": {"transcript": "Order the blue pods"}}
    assert spoken.words(said) == f"Order the blue pods\n\n{spoken.NOTE}"
    assert spoken.noted(spoken.words(said)) == spoken.words(said)
    assert spoken.words({"text": "Typed", **said}) == "Typed"
    for nothing in ({}, {"voice": None}, {"voice": {"transcript": " "}}, {"voice": "x"}):
        assert spoken.words(nothing) == ""


def test_the_page_and_the_kit_write_the_same_line():
    repo = Path(__file__).resolve().parents[2]
    pages = repo / "workspace-addons" / "dashboard" / "src" / "orch_dashboard" / "web" / "pages"
    kit = repo / "workspace" / "src" / "orch_ui" / "static"
    for f in (pages / "livevoice.js", kit / "composer.js"):
        assert f"'{spoken.NOTE}'" in f.read_text("utf-8"), f.name
