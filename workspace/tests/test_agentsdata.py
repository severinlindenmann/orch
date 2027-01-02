"""The adapter split preserves the original data and defines fragment precedence."""

import json

import pytest

from orch import agentsdata


def test_empty_fragments_give_exactly_base_and_package_has_all_parts():
    base = json.loads((agentsdata.agents_dir() / "base.json").read_bytes())
    for name in agentsdata.FRAGMENTS:
        if name == "reminder":  # B9: the work-check hooks (not empty)
            continue
        if name == "login":  # ORCH-44: how a tool tells when its login runs out (tests/test_logins.py)
            continue
        if name == "switches":  # ORCH-842: each tool's per-folder switches, read by the Skills add-on
            got = json.loads((agentsdata.agents_dir() / "switches.json").read_bytes())
            assert {a: set(v) for a, v in got["adapters"].items()} == {
                "claude": {"folder_switches"},
                "codex": {"folder_switches"},
            }
            continue
        got = json.loads((agentsdata.agents_dir() / f"{name}.json").read_bytes())
        if name == "connections":  # W2b 1.10: only the settings locations (inventory.md)
            assert {a: set(v) for a, v in got["adapters"].items()} == {
                "claude": {"mcp_settings", "connection_check", "skill_dirs"},  # ORCH-48, ORCH-416
                "codex": {"mcp_settings", "skill_dirs"},
                "generic": {"mcp_settings"},  # ORCH-1819: Copilot CLI's file (no orch adapter of its own)
            }
        elif name == "capabilities":  # W2b 1.8: what the record can learn from the tool's stream
            assert got == {
                "adapters": {
                    "claude": {
                        "capabilities": {"activity": "live"},
                        "oneshot": {"events": "claude-stream-json/1"},
                    }
                }
            }
        else:
            assert got == {}
    merged = agentsdata.load()
    rem = json.loads((agentsdata.agents_dir() / "reminder.json").read_bytes())["adapters"]["claude"]
    assert merged["adapters"]["claude"]["reminder_hooks"] == rem["reminder_hooks"]
    assert merged["adapters"]["claude"]["oneshot"]["settings_args"] == rem["oneshot"]["settings_args"]
    # W2b 1.7: the record hook, before and after every tool call (a failed one too), in the same blob as the
    # reminder hooks
    assert merged["adapters"]["claude"]["record_hooks"] == {
        "PreToolUse": "orch record hook",
        "PostToolUse": "orch record hook",
        "PostToolUseFailure": "orch record hook",
    }
    for adapter in merged["adapters"].values():
        adapter.pop("mcp_settings", None)
        adapter.pop("skill_dirs", None)  # ORCH-416: the tool's own skill folders for the inventory
        adapter.pop("connection_check", None)  # ORCH-48
        adapter.pop("folder_switches", None)  # ORCH-842
        if adapter is not merged["adapters"]["claude"]:
            adapter.pop("login", None)  # ORCH-48: Codex has one too
    for key in (
        "reminder_hooks",
        "step_hooks",
        "stop_hooks",
        "words_hooks",
        "record_hooks",
        "guard_hooks",
        "reminder",
        "login",
    ):
        merged["adapters"]["claude"].pop(key)
    merged["adapters"]["claude"]["oneshot"].pop("settings_args")
    merged["adapters"]["claude"]["oneshot"].pop("events")
    merged["adapters"]["claude"]["capabilities"].pop("activity")
    assert merged == base
    assert {p.name for p in agentsdata.agents_dir().iterdir()} == {
        "base.json",
        "capabilities.json",
        "clean_start.json",  # ORCH-4380: read by sandbox_env.py, not a fragment
        "connections.json",
        "login.json",
        "readonly.json",
        "reminder.json",
        "sandbox_macos.json",  # ORCH-4381: read by sandbox_macos.py, not a fragment
        "server.json",  # ORCH-4567: read by the fleet add-on, not a fragment
        "switches.json",
        "updates.json",  # ORCH-589: read by toolupdates.py, not a fragment
    }


@pytest.fixture
def data(tmp_path):
    (tmp_path / "base.json").write_text(
        json.dumps({"adapters": {"example": {"nested": {"a": 1}, "list": [1]}}})
    )
    for name in agentsdata.FRAGMENTS:
        (tmp_path / f"{name}.json").write_text("{}")
    return tmp_path


def test_merge(data):
    for i, name in enumerate(agentsdata.FRAGMENTS):
        fragment = {"adapters": {"example": {"nested": {name: i}, "list": [i], "scalar": i}}}
        (data / f"{name}.json").write_text(json.dumps(fragment))
    adapter = agentsdata.load(data)["adapters"]["example"]
    last = len(agentsdata.FRAGMENTS) - 1
    assert adapter["nested"] == {"a": 1, **{n: i for i, n in enumerate(agentsdata.FRAGMENTS)}}
    assert adapter["list"] == [last]
    assert adapter["scalar"] == last


@pytest.mark.parametrize("fragment", [[], None, 1, {"adapters": {"new": {}}}, {"adapters": []}])
def test_invalid_fragment(data, fragment):
    (data / "readonly.json").write_text(json.dumps(fragment))
    with pytest.raises(RuntimeError):
        agentsdata.load(data)
