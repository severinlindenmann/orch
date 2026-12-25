"""iOS builds in CI only (ORCH-2601): the setting, the rule in a helper's start text, and the refusal of a
simulator or Xcode start with the CI workflow to use instead."""

import io
import json
import sys

import pytest

from orch import cli, config, iosbuilds, protected, runs, tickets
from orch.errors import Refused


@pytest.fixture
def flows(proj):
    d = proj / ".github" / "workflows"
    d.mkdir(parents=True)
    (d / "ci.yml").write_text("on: [push]\njobs:\n  t:\n    steps:\n      - run: pytest\n")
    (d / "mobile.yml").write_text(
        "on:\n  workflow_dispatch:\n  push:\njobs:\n  ios:\n    steps:\n"
        "      - run: xcodebuild test -scheme App\n"
    )
    return proj


def test_the_setting_is_off_until_a_person_turns_it_on(proj, capsys):
    assert config.ios_builds(proj) == "here"
    assert cli.main(["config", "set", "workspace.ios_builds", "ci", "--by", "human:t"]) == 0
    assert "iOS builds and tests run in CI only" in capsys.readouterr().out
    assert config.ios_builds(proj) == "ci"
    assert cli.main(["config", "get", "workspace.ios_builds"]) == 0
    assert capsys.readouterr().out.strip() == "ci"
    assert cli.main(["config", "set", "workspace.ios_builds", "here", "--by", "human:t"]) == 0
    assert config.ios_builds(proj) == "here"
    assert "ios_builds" not in config.path(proj).read_text()  # the default leaves no line behind
    with pytest.raises(Refused):
        config.set_ios_builds(proj, "sometimes")


def test_a_helper_cannot_change_it(proj, capsys):
    assert cli.main(["config", "set", "workspace.ios_builds", "here", "--by", "agent:claude"]) != 0
    assert "Only a person" in capsys.readouterr().err


def test_a_hand_edited_odd_value_means_no_rule(proj):
    config.set_key(proj, "workspace", "ios_builds", "maybe")
    assert config.ios_builds(proj) == "here"


@pytest.mark.parametrize(
    "cmd",
    [
        "xcodebuild test -scheme App -destination 'platform=iOS Simulator,name=iPhone 16'",
        "cd mobile && xcodebuild -project App.xcodeproj build",
        "set -o pipefail && env NSUnbufferedIO=YES xcodebuild build-for-testing | xcbeautify",
        "/usr/bin/xcodebuild archive",
        "xcrun xcodebuild test",
        "xcrun --sdk iphonesimulator xcodebuild build",
        "DEVELOPER_DIR=/Applications/Xcode.app xcodebuild clean build",
        "time caffeinate -i xcodebuild test",
        "timeout 600 xcodebuild test",
        'bash -c "xcodebuild test -scheme App"',
        "(cd mobile; xcodebuild test)",
        "out=$(xcodebuild test 2>&1)",
        "for s in App Widget; do xcodebuild test -scheme $s; done",
        "if true; then xcodebuild test; fi",
        "{ xcodebuild test; }",
        "bash -lc 'cd mobile && xcodebuild test'",
        "eval 'xcodebuild test'",
        'echo "$(xcodebuild build)"',
        'echo "log: `xcodebuild build`"',
        "ls | xargs -n 1 xcodebuild test -scheme",
        '"$DEVELOPER_DIR"/usr/bin/xcodebuild test',
        "echo 'it is quoted'; xcodebuild test",
        "bash <<EOF\nxcodebuild test\nEOF",
        "cat <<'EOF' > notes.txt\nwe build in CI\nEOF\nxcodebuild test",
        "true # a note\nxcodebuild test",
    ],
)
def test_an_xcode_build_is_found(cmd):
    assert iosbuilds.find_start(cmd) == iosbuilds.BUILD


@pytest.mark.parametrize(
    "cmd",
    [
        "xcrun simctl boot 'iPhone 16'",
        "xcrun simctl bootstatus ABCD -b",
        "xcrun simctl create test-phone 'iPhone 16'",
        "simctl boot booted",
        "xcrun simctl install booted App.app && xcrun simctl launch booted io.orch.app",
        "open -a Simulator",
        "open -a Simulator --args -CurrentDeviceUDID ABCD",
        "open /Applications/Xcode.app/Contents/Developer/Applications/Simulator.app",
        "/Applications/Xcode.app/Contents/Developer/Applications/Simulator.app/Contents/MacOS/Simulator",
    ],
)
def test_a_simulator_start_is_found(cmd):
    assert iosbuilds.find_start(cmd) == iosbuilds.SIMULATOR


@pytest.mark.parametrize(
    "cmd",
    [
        "xcodebuild -version",
        "xcodebuild -list -project App.xcodeproj",
        "xcodebuild -showsdks",
        "xcodebuild -showBuildSettings -scheme App",
        "xcrun simctl list devices",
        "xcrun simctl shutdown all",
        "xcrun simctl delete unavailable",
        "xcrun --show-sdk-path",
        "grep -rn xcodebuild .github/workflows",
        "echo 'run xcodebuild test in CI'",
        "git commit -m 'no xcodebuild on the host'",
        # ORCH-5615: text inside quotes is no command, whatever it holds
        'rg "xcodebuild|simctl boot" .github',
        "grep -rnE 'xcodebuild|simctl boot' .github | head",
        'git commit -m "phone: fix flake; xcodebuild test passes in CI now"',
        'gh pr create --body "Evidence:\nxcodebuild test ran in CI"',
        'gh pr create --body "Evidence:\n- xcodebuild test ran in CI\n- xcrun simctl boot is not run here"',
        "git commit -m 'one\n\nxcodebuild test && xcrun simctl boot now run in CI (see mobile.yml)'",
        "gh pr create --title x --body \"$(cat <<'EOF'\n## Tests\n- xcodebuild test ran in CI\n"
        "1) it's green; open -a Simulator is not needed\nEOF\n)\"",
        "cat > notes.md <<EOF\nxcodebuild test\nopen -a Simulator\nEOF",
        "cat <<-'END' | tee notes.md\n\txcodebuild test\n\tEND",
        "ssh buildbox 'xcodebuild test'",
        "ls # xcodebuild test; it's run in CI",
        'echo "a \\"quoted\\" word; xcodebuild test"',
        "echo xcodebuild test",
        "gh workflow run mobile.yml --ref my-branch",
        "open -a Safari https://example.com",
        "cat docs/Simulator.md",
        "swift build",
        "ls",
        "",
    ],
)
def test_other_commands_pass(cmd):
    assert iosbuilds.find_start(cmd) is None


def test_off_means_no_refusal_and_no_line_in_the_start_text(flows):
    assert iosbuilds.verdict(flows, "xcodebuild test", flows) is None
    assert iosbuilds.prompt_lines(flows) == []


def test_the_refusal_names_the_ci_workflow_that_builds_the_ios_app(flows):
    config.set_ios_builds(flows, "ci")
    why = iosbuilds.verdict(flows, "xcodebuild test -scheme App", flows)
    assert why.startswith("This would start an Xcode build on this computer.")
    assert ".github/workflows/mobile.yml" in why and "gh workflow run mobile.yml --ref <branch>" in why
    assert "ci.yml" not in why
    sim = iosbuilds.verdict(flows, "xcrun simctl boot 'iPhone 16'", flows)
    assert sim.startswith("This would start an iOS Simulator on this computer.") and "mobile.yml" in sim
    assert iosbuilds.verdict(flows, "xcodebuild -version", flows) is None
    assert iosbuilds.verdict(flows, "ls", flows) is None


def test_the_workflow_is_found_from_a_folder_inside_the_project_and_from_the_workspace(flows, tmp_path):
    config.set_ios_builds(flows, "ci")
    deep = flows / "mobile" / "ios"
    deep.mkdir(parents=True)
    assert "mobile.yml" in iosbuilds.verdict(flows, "xcodebuild test", deep)
    away = tmp_path.parent / f"{tmp_path.name}_copy"  # a run in its own copy with no workflows of its own
    away.mkdir()
    assert "mobile.yml" in iosbuilds.verdict(flows, "xcodebuild test", away)


def test_a_workflow_that_cannot_be_started_by_hand_is_named_without_the_command(flows):
    config.set_ios_builds(flows, "ci")
    (flows / ".github" / "workflows" / "mobile.yml").write_text(
        "on: [push]\njobs:\n  i:\n    run: xcodebuild test\n"
    )
    why = iosbuilds.verdict(flows, "xcodebuild test", flows)
    assert ".github/workflows/mobile.yml" in why and "gh workflow run" not in why


def test_without_such_a_workflow_it_still_refuses_and_says_what_to_do(proj):
    config.set_ios_builds(proj, "ci")
    why = iosbuilds.verdict(proj, "xcodebuild test", proj)
    assert "never start an iOS Simulator or an Xcode build on this computer" in why
    assert "the project's CI" in why and "orch ask" in why


def run_hook(monkeypatch, capsys, payload, root):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setenv("ORCH_ROOT", str(root))
    assert protected.hook_main(["protected-check", "--hook", "claude"]) == 0
    return capsys.readouterr().out


def test_the_before_tool_hook_refuses_the_start_with_the_setting_on(flows, monkeypatch, capsys):
    bash = {"tool_name": "Bash", "tool_input": {"command": "xcodebuild test -scheme App"}, "cwd": str(flows)}
    assert run_hook(monkeypatch, capsys, bash, flows) == ""  # off: it runs
    config.set_ios_builds(flows, "ci")
    out = json.loads(run_hook(monkeypatch, capsys, bash, flows))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    why = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "an Xcode build" in why and ".github/workflows/mobile.yml" in why
    boot = {**bash, "tool_input": {"command": "xcrun simctl boot 'iPhone 16'"}}
    assert "iOS Simulator" in run_hook(monkeypatch, capsys, boot, flows)
    ok = {**bash, "tool_input": {"command": "gh workflow run mobile.yml --ref my-branch"}}
    assert run_hook(monkeypatch, capsys, ok, flows) == ""
    read = {"tool_name": "Read", "tool_input": {"file_path": "xcodebuild"}}
    assert run_hook(monkeypatch, capsys, read, flows) == ""


def test_the_record_hook_with_the_tool_refuses_it_too(flows, monkeypatch, capsys):
    from orch import cli_record

    config.set_ios_builds(flows, "ci")
    monkeypatch.setenv("ORCH_ROOT", str(flows))
    bash = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(flows),
            "tool_input": {"command": "xcodebuild test"}, "tool_use_id": "toolu_x1"}  # fmt: skip
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(bash) + "\n"))
    assert cli_record.hook_main(["record", "hook", "--with", "claude"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_every_helper_is_told_the_rule_at_its_start_only_with_the_setting_on(flows):
    t = tickets.create(flows, "Fix the phone list", "human:t")
    assert "iOS" not in runs.fresh_prompt(t, [], flows)
    assert "iOS" not in runs.resume_prompt(t, [], None, "claude", flows)
    config.set_ios_builds(flows, "ci")
    for text in (runs.fresh_prompt(t, [], flows), runs.resume_prompt(t, [], None, "claude", flows)):
        assert "Builds and tests of the iOS app run in CI only" in text
        assert "never start an iOS Simulator or an Xcode build on this computer" in text
        assert ".github/workflows/mobile.yml" in text


def test_a_workspace_without_an_iphone_app_gets_no_line_but_keeps_the_refusal(proj):
    # ORCH-4576: the setting on in a workspace with no iPhone app (no Xcode project, no CI that builds one)
    d = proj / ".github" / "workflows"
    d.mkdir(parents=True)
    (d / "ci.yml").write_text("on: [push]\njobs:\n  t:\n    steps:\n      - run: pytest\n")
    (proj / "node_modules" / "x" / "App.xcodeproj").mkdir(parents=True)  # a tool's folder is not an app
    config.set_ios_builds(proj, "ci")
    assert iosbuilds.ios_app(proj) == (False, None)
    assert iosbuilds.prompt_lines(proj) == []
    t = tickets.create(proj, "Write the letter", "human:t")
    assert "iOS" not in runs.fresh_prompt(t, [], proj)
    assert "iOS" not in runs.resume_prompt(t, [], None, "claude", proj)
    assert iosbuilds.verdict(proj, "xcodebuild test", proj) is not None  # the guard stays on


def test_an_xcode_project_below_the_workspace_is_an_iphone_app(proj):
    config.set_ios_builds(proj, "ci")
    (proj / "app" / "ios" / "App.xcodeproj").mkdir(parents=True)
    has_app, flow = iosbuilds.ios_app(proj)
    assert has_app and flow is None
    [line] = iosbuilds.prompt_lines(proj)
    assert "never start an iOS Simulator or an Xcode build" in line and "orch ask" in line


def test_a_git_project_in_the_workspace_with_an_ios_workflow_is_found(proj):
    # a workspace of several git projects: the app's CI sits in a project folder, not at the workspace
    d = proj / "mono" / ".github" / "workflows"
    d.mkdir(parents=True)
    (d / "mobile.yml").write_text("on:\n  workflow_dispatch:\njobs:\n  i:\n    run: xcodebuild test\n")
    config.set_ios_builds(proj, "ci")
    assert iosbuilds.ios_app(proj) == (True, (".github/workflows/mobile.yml", True))
    [line] = iosbuilds.prompt_lines(proj)
    assert ".github/workflows/mobile.yml" in line


def test_a_look_cut_short_keeps_the_line(proj, monkeypatch):
    monkeypatch.setattr(iosbuilds, "MAX_ENTRIES", 3)
    for n in range(5):
        (proj / f"f{n}.txt").write_text("x")
    config.set_ios_builds(proj, "ci")
    assert iosbuilds.ios_app(proj) == (True, None)
    assert len(iosbuilds.prompt_lines(proj)) == 1


def test_the_skill_names_the_rule():
    from pathlib import Path

    skill = Path(__file__).parents[1] / "skills" / "orch"
    core, page = ((skill / f).read_text(encoding="utf-8") for f in ("SKILL.md", "topics/ios.md"))
    assert "workspace.ios_builds" in core and "iOS Simulator or Xcode build" in core
    assert "workspace.ios_builds" in page and "never start an iOS Simulator or an Xcode build" in page
