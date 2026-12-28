"""A repeated-refusal report names the refused command (#6821)."""

import json

from orch import refusals

from orch_fleet.cli import main


def test_a_refusal_goes_to_the_count_with_its_words_and_command(tmp_path, monkeypatch):
    left = tmp_path / "refusal"
    left.touch()
    monkeypatch.setenv(refusals.HAND, str(left))
    monkeypatch.setenv("ORCH_ADDON", "fleet")
    monkeypatch.delenv("ORCH_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["apply", "private-fleet.yaml", "--plan"]) == 2
    said = json.loads(left.read_text(encoding="utf-8"))
    assert said["typed"] == "orch fleet apply … --plan" and len(said["text"]) > 10
    assert "private-fleet" not in str(said)
