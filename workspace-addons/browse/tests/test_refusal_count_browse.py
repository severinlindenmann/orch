"""A repeated-refusal report names the refused command (#6821)."""

import json
from pathlib import Path

from orch_browse.cli import main

# Browse does not install the core: its tests read it from the source tree, as test_all_sites.py does
CORE = Path(__file__).resolve().parents[3] / "workspace" / "src"


def test_a_refusal_goes_to_the_count_with_its_words_and_command(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(CORE))
    from orch import refusals

    left = tmp_path / "refusal"
    left.touch()
    monkeypatch.setenv(refusals.HAND, str(left))
    monkeypatch.setenv("ORCH_ADDON", "browse")
    monkeypatch.delenv("ORCH_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["look", "--ticket", "t_private1"]) == 2
    said = json.loads(left.read_text(encoding="utf-8"))
    assert said["typed"] == "orch browse look --ticket" and len(said["text"]) > 10
    assert "t_private1" not in str(said)
