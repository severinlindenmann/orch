"""A repeated-refusal report names the refused command (#6821)."""

import json

from orch import refusals

from orch_files.cli import main


def test_a_refusal_goes_to_the_count_with_its_words_and_command(tmp_path, monkeypatch):
    left = tmp_path / "refusal"
    left.touch()
    monkeypatch.setenv(refusals.HAND, str(left))
    monkeypatch.setenv("ORCH_ADDON", "files")
    monkeypatch.delenv("ORCH_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".orch").mkdir()
    from orch_files import cli

    def boom(*_):
        raise RuntimeError("private-word")

    monkeypatch.setattr(cli, "_manage", boom)
    assert main(["stop"]) == 2
    said = json.loads(left.read_text(encoding="utf-8"))
    assert said["typed"] == "orch files stop" and len(said["text"]) > 0
    assert "private-word" not in str(said)
