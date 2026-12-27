"""ORCH-5189: what the workspace already has of contracts/mcp-shared.md (shared MCP servers through the relay). The
rules themselves are checked by contracts/validate.py mcp-shared; the door replays the rest once it is built (ORCH-5192)."""

import json
from pathlib import Path

import pytest

from orch import mcpdoor, mcpdoor_up, mcplist

VEC = json.loads(
    (Path(__file__).parents[2] / "contracts" / "vectors" / "mcp-shared-v1.json").read_text(encoding="utf-8")
)


def _marked(schema, args):
    for name, prop in schema["properties"].items():
        if name not in args or args[name] is None:
            continue
        if "x-mcp-header" in prop:
            yield f"mcp-param-{prop['x-mcp-header'].lower()}", args[name]
        elif "properties" in prop:
            yield from _marked(prop, args[name])


def test_a_header_value_is_written_as_the_door_writes_one():
    seen = 0
    for c in VEC["params"]:
        if c["headers"] == "cannot be ticked":
            continue
        for header, value in _marked(c["schema"], c["arguments"]):
            if isinstance(value, str):
                assert mcpdoor_up._header(value) == c["headers"][header], c["name"]
                seen += 1
    assert seen >= 5


def test_the_names_a_relay_may_share_are_names_the_workspace_takes():
    taken = {n for c in VEC["refresh"] for n, where in c["from"].items() if where == "relay"}
    left_out = {n for c in VEC["refresh"] for n in c["refresh"].get("mcp_shared", {})} - taken
    assert taken and all(mcplist.NAME_RE.match(n) for n in taken)
    assert {n for n in left_out if not mcplist.NAME_RE.match(n)} == {"CRM", "a/b"}
    assert all(mcplist.TOOL_RE.match(t["name"]) for s in VEC["servers"].values() for t in s["tools"])


@pytest.mark.parametrize("name", ["batch", "not-json", "an-answer-is-no-message", "id-null"])
def test_a_message_the_relay_refuses(name):
    raw = next(c["raw"] for c in VEC["messages"] if c["name"] == name)
    if name in ("batch", "not-json"):  # the door stops these two itself, the relay is not asked
        with pytest.raises(mcpdoor.BadMessage):
            mcpdoor.request_of(raw)
    else:  # the door takes them for no request, so it waits for no answer
        assert not mcpdoor.is_request(mcpdoor.request_of(raw))


def test_a_doubled_name_means_the_same_to_the_door_and_the_relay():
    raw = next(c["raw"] for c in VEC["messages"] if c["name"] == "doubled-name-last-counts")
    assert mcpdoor.request_of(raw)["params"]["name"] == "delete_customer"


def test_the_words_for_a_blocked_tool_are_the_doors():
    text = VEC["errors"]["blocked_here"]["text"]
    source = Path(mcpdoor.__file__).read_text(encoding="utf-8")
    assert text.replace("{server}", "{up.name}") in source
