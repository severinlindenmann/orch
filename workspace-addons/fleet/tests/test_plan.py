import copy

import pytest

from orch_fleet import plan
from orch_fleet.fleetfile import Refused, parse


def state_of(ff):
    return {"version": 1, "install": ff.install,
            "objects": {k: {"fields": copy.deepcopy(v)} for k, v in plan.wanted(ff).items()}}  # fmt: skip


def test_first_run_adds_everything(sample_text):
    ff = parse(sample_text)
    changes = plan.plan(ff, {"objects": {}})
    assert {c.action for c in changes} == {"add"}
    keys = [c.key for c in changes]
    assert keys[0] == "server/main" and "workspace/kunde-a" in keys and "group/kunde-x" in keys
    text = "\n".join(plan.lines(ff, changes))
    assert "+ workspace kunde-a: new" in text and "nothing was changed" in text


def test_same_file_twice_changes_nothing(sample_text):
    ff = parse(sample_text)
    changes = plan.plan(ff, state_of(ff))
    assert {c.action for c in changes} == {"keep"}
    assert plan.lines(ff, changes)[-1] == "Nothing to change."


def test_one_field_changes_one_line(sample_text):
    ff = parse(sample_text)
    state = state_of(ff)
    changed = parse(sample_text.replace("budget: { usd: 50 }", "budget: { usd: 80 }"))
    changes = plan.plan(changed, state)
    moved = [c for c in changes if c.action == "change"]
    assert [c.key for c in moved] == ["workspace/kunde-b"]
    assert moved[0].fields == {"budget_usd": [50, 80]}
    assert "~ workspace kunde-b: budget USD 50 -> 80" in "\n".join(plan.lines(changed, changes))


def test_rights_change_shows_old_and_new(sample_text):
    ff = parse(sample_text)
    state = state_of(ff)
    changes = plan.plan(
        parse(sample_text.replace("{ files: true, apps: false }", "{ files: true, apps: true }")), state
    )
    (c,) = [c for c in changes if c.action == "change"]
    assert "publish files -> files, apps" in "\n".join(plan.lines(ff, [c]))


def test_fixed_field_is_refused_with_line(sample_text):
    ff = parse(sample_text)
    state = state_of(ff)
    text = sample_text.replace("    code: KB", "    code: KC")
    line = text.splitlines().index("    code: KC") + 1
    with pytest.raises(Refused) as e:
        plan.plan(parse(text), state)
    assert str(e.value).startswith(f"Line {line}: workspace kunde-b has code 'KB'")


def test_other_install_is_refused(sample_text):
    ff = parse(sample_text)
    with pytest.raises(Refused, match="install 'kunde-y'"):
        plan.plan(ff, {"install": "kunde-y", "objects": {}})


def test_gone_from_file_is_only_reported(sample_text):
    ff = parse(sample_text)
    state = state_of(ff)
    state["objects"]["workspace/kunde-old"] = {"fields": {"user": "kunde-old"}}
    changes = plan.plan(ff, state)
    (c,) = [c for c in changes if c.action == "orphan"]
    assert c.key == "workspace/kunde-old"
    out = "\n".join(plan.lines(ff, changes))
    assert "! workspace kunde-old: on this server but not in the file" in out
    assert "Nothing to change. 1 not in the file." in out


def test_no_secret_value_in_plan(sample_text, state_dir):
    from orch_fleet import store

    store.FileStore().put("claude-api-kunde-a", "value-that-must-not-show")
    ff = parse(sample_text)
    changes = plan.plan(ff, {"objects": {}})
    out = "\n".join(plan.lines(ff, changes)) + repr([c.as_json() for c in changes])
    assert "key item claude-api-kunde-a" in out and "value-that-must-not-show" not in out


def test_checksum_change_shows(sample_text):
    ff = parse(sample_text)
    state = state_of(ff)
    old = "682fbae20f3428bcec4c117c57bea18d438c4758d972909b41dbe22884e0d6b8"
    changes = plan.plan(parse(sample_text.replace(old, "f" * 64)), state)
    (c,) = [c for c in changes if c.action == "change"]
    assert (
        c.key == "release/relay"
        and "checksum x86_64 682fbae20f34... -> ffffffffffff..." in plan.lines(ff, [c])[1]
    )


def test_firewall_setting_change_shows(sample_text):
    ff = parse(sample_text)
    changes = plan.plan(
        parse(sample_text.replace("keep_public_ssh: false", "keep_public_ssh: true")), state_of(ff)
    )
    assert [c.fields for c in changes if c.action == "change"] == [{"keep_public_ssh": [False, True]}]
