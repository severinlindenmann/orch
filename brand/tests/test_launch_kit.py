"""The launch kit (brand/launch): the social preview fits GitHub, and the numbers card counts what it says."""

import importlib.util
import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "brand" / "launch"


def test_social_preview_fits_github():
    f = ROOT / "docs" / "images" / "social-preview.png"
    data = f.read_bytes()
    assert struct.unpack(">II", data[16:24]) == (1280, 640)
    assert len(data) < 1_000_000  # GitHub takes up to 1 MB


def test_every_picture_the_kit_shows_is_there():
    words = (KIT / "parts.js").read_text(encoding="utf-8")
    shots = set(re.findall(r"\['(\d-[a-z]+)',", words)) | set(
        re.findall(r"shots/(\d-[a-z]+)\.png", words)
    )
    assert shots and all((KIT / "shots" / f"{s}.png").is_file() for s in shots)


def test_the_refusal_is_what_orch_prints():
    said = re.search(
        r"const REFUSED = '([^']+)'", (KIT / "parts.js").read_text(encoding="utf-8")
    ).group(1)
    assert f"Refused: {said}" in (KIT / "shots" / "terminal.txt").read_text(
        encoding="utf-8"
    )
    code = (ROOT / "workspace" / "src" / "orch").rglob("*.py")
    assert any(said.rstrip(".") in f.read_text(encoding="utf-8") for f in code)


def test_numbers_count_done_tasks_and_their_evidence(tmp_path):
    spec = importlib.util.spec_from_file_location("launch_numbers", KIT / "numbers.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    done = lambda *kinds: {"done": True, "evidence": [{"type": k} for k in kinds]}
    ticket = {"status": "done", "created_at": "2026-12-01T08:00:00Z",
              "checklist": [done("note"), done("note", "pr"), done("file"), done(), {"done": False}]}  # fmt: skip
    (tmp_path / "t_a.json").write_text(json.dumps(ticket), encoding="utf-8")
    n = mod.count(tmp_path)
    assert (n["tickets_done"], n["tasks_done"], n["with_evidence"], n["solid"]) == (
        1,
        4,
        3,
        2,
    )
    assert n["first"] == n["last"] == "2026-12-01"
