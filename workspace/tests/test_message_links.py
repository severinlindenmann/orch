"""Every kind of address a helper sends reaches the person's devices whole (ORCH-5778): the short first line
is never cut inside an address, so no phone turns the rest of a view token or file key into a link."""

import json
import re
from pathlib import Path

import pytest
from fakes import WS

from orch import onesend

CASES = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts" / "vectors" / "message-links-v1.json").read_text(
        encoding="utf-8"
    )
)["cases"]
_ADDRESS = re.compile(r"https?://[^\s<>()\[\]]+")


def _sent(root, kind, body):
    v1 = {
        "schema": "orch.msg/1",
        "id": "m_links000000001",
        "from": WS,
        "to": "phones",
        "type": kind,
        "created_at": "2026-12-24T20:00:00Z",
        "body": body,
    }
    m = onesend.to_person(root, v1)
    assert m is not None
    return m


@pytest.mark.parametrize("kind", ["text", "question"])
@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_every_address_goes_out_whole(proj, kind, case):
    body = {"text": case["text"]}
    if kind == "question":
        body |= {"question_id": "q1", "options": ["Yes", "No"], "recommended": "Yes"}
    m = _sent(proj, kind, body)
    both = m["summary"] + "\n" + m.get("details", "")
    for link in case["links"]:
        assert link in both
    if case["links"]:  # what looks like an address in the short line is a whole one
        for found in _ADDRESS.findall(m["summary"]):
            assert any(found.rstrip(".") == link for link in case["links"]), found
    assert len(m["summary"]) <= 200


def test_a_long_line_without_an_address_at_the_cut_is_cut_as_before(proj):
    text = "https://example.com/a " + "b" * 400
    assert _sent(proj, "text", {"text": text})["summary"] == onesend.fallback_summary(text)


def test_an_address_longer_than_the_short_line_leaves_a_word_there(proj):
    text = "https://example.com/" + "a" * 400
    m = _sent(proj, "text", {"text": text})
    assert m["summary"] == "link…" and m["details"] == text


def test_the_phone_app_replays_the_same_cases():
    root = Path(__file__).resolve().parents[2]
    name = "message-links-v1.json"
    copy = root / "mobile" / "OrchMobileTests" / "Fixtures" / name
    assert copy.read_bytes() == (root / "contracts" / "vectors" / name).read_bytes()
