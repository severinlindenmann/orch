"""The workspace-to-workspace flows run before every merge that touches the relay path (ORCH-2552, R3.4).

MSG-A to MSG-G (e2e/scenarios_w2w.py, ORCH-2530) ran nightly and by hand only, so a break of workspace messaging
could merge. ci.yml now calls e2e-w2w.yml on every pull request and queue group whose files match its filter w2w; the
queue's local check sends such a group to GitHub (scripts/ci_light.py W2W). The phone walk stays nightly and by hand.
Plain text over the workflow files (no YAML package), like test_ci_queue_skip.py.
"""

import importlib.util
import re
import subprocess
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
CI = (WF / "ci.yml").read_text(encoding="utf-8")
W2W = (WF / "e2e-w2w.yml").read_text(encoding="utf-8")
FLOWS = ["MSG-A", "MSG-B", "MSG-C", "MSG-D", "MSG-E", "MSG-F", "MSG-G", "MSG-H"]  # H: the new format to phones
CHAT = ["MSG-CHAT", "MSG-CTX"]  # ORCH-5124: a chat between two workspaces stays a chat; MSG-CTX: ORCH-6422
# in a browser: ORCH-6422 the same chat through two dashboards; ORCH-5126 a result on the ticket that asked for it
CLICK = ["MSG-CHAT-UI", "MSG-P"]
# ORCH-2835: relay fan-out flows with no browser (e2e/scenarios_fanout.py); MSG-N: ORCH-2872; MSG-O: ORCH-5607
FANOUT = ["MSG-K", "MSG-L", "MSG-N", "MSG-O", "MSG-GROUP", "MSG-GROUP-WEB"]  # MSG-GROUP: ORCH-6736, WEB in a browser
HARD = ["MSG-CLOCK", "MSG-NIGHT"]  # real-life trouble on the phone side (e2e/scenarios_hard.py), no browser


def _light():
    spec = importlib.util.spec_from_file_location("ci_light_w2w", ROOT / "scripts" / "ci_light.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _job(text: str, name: str) -> str:
    body = text[text.index("\njobs:\n") :]
    m = re.search(rf"^  {re.escape(name)}:\n((?:(?!  \S).*\n|\n)*)", body + "\n", re.MULTILINE)
    assert m, f"no job {name}"
    return m.group(1)


def _globs() -> list[str]:
    m = re.search(r"^            w2w: \[(.+)\]$", CI, re.MULTILINE)
    assert m, "ci.yml has no paths filter w2w"
    return re.findall(r"'([^']+)'", m.group(1))


def _glob_re(glob: str) -> re.Pattern[str]:
    """The filter's glob as a pattern: ** is any path below, * is any text inside one name."""
    out = ""
    for part in re.split(r"(\*\*|\*)", glob):
        out += ".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
    return re.compile(out + "$")


def test_ci_runs_the_flows_by_path_on_pull_requests_queue_groups_and_the_develop_push():
    job = _job(CI, "e2e-w2w")
    # by path alone: a light pull request, a queue group and the push to develop (it writes the build cache), never
    # the nightly run (the paths filter does not run on a schedule; the full e2e runs the flows that night)
    assert re.search(r"^    if: needs\.changes\.outputs\.w2w == 'true'$", job, re.MULTILINE)
    assert re.search(r"^    uses: \./\.github/workflows/e2e-w2w\.yml$", job, re.MULTILINE)
    assert "secrets" not in job
    assert "      w2w: ${{ !contains(steps.tested.outputs.tested, ',w2w,') && steps.f.outputs.w2w || '' }}\n" in CI
    last = CI[CI.rindex("\n    needs: [") :].split("\n", 2)[1]  # the roll-up job GitHub requires is the last one
    assert "e2e-w2w" in [n.strip() for n in last.split("[", 1)[1].rstrip("]").split(",")]  # a red flow: red check


def test_the_filter_names_the_relay_path():
    hit = [_glob_re(g) for g in _globs()]
    for f in (
        "relay/src/main.rs",
        "relay/web/app/core.js",
        "workspace/src/orch/relay.py",
        "workspace/src/orch/relay_view.py",
        "workspace/src/orch/builtin/relay/skills/orch-relay/SKILL.md",
        "workspace/src/orch/chat.py",
        "workspace/src/orch/chat_groups.py",
        "workspace/src/orch/cli_chat.py",
        "workspace/src/orch/msgtrust.py",
        "workspace/src/orch/phone_view.py",
        "workspace/src/orch/people.py",
        "workspace-addons/automation/src/orch_automation/loop.py",
        "contracts/relay-api.md",
        "contracts/message.schema.json",
        "e2e/scenarios_w2w.py",
        "e2e/fixtures/w2w-agent/agent.py",
        ".github/workflows/e2e-w2w.yml",
    ):
        assert any(r.match(f) for r in hit), f
    for f in (
        "docs/x.md",
        "workspace/src/orch/tickets.py",
        "workspace/src/orch/phonebook.py",
        "workspace-addons/dashboard/src/orch_dashboard/data.py",
        "workspace-addons/automation/tests/test_loop.py",
        "mobile/OrchMobile/App.swift",
        "publish/src/main.rs",
        "e2e/run.sh",
        "e2e/scenarios_ws.py",
    ):
        assert not any(r.match(f) for r in hit), f


def test_a_change_of_the_command_lines_words_runs_the_flows():
    """#7213 changed how every refusal ends (cli.py, nextstep.py); the flows read those lines and did not run, so it
    merged and develop was red (ORCH-6650). The four files that word what every command says start them."""
    hit = [_glob_re(g) for g in _globs()]
    light = _light()
    for name in ("cli", "nextstep", "refusals", "errors"):
        f = f"workspace/src/orch/{name}.py"
        assert (ROOT / f).is_file(), f"{f} moved: name its new place in the filter w2w"
        assert any(r.match(f) for r in hit), f
        assert light.github_only([f]) == [f], f
    # one command's own file does not: that would be three jobs more for about every tenth merge
    for f in ("workspace/src/orch/cli_shot.py", "workspace/src/orch/cli_job.py"):
        assert not any(r.match(f) for r in hit), f


def test_the_local_group_check_sends_the_same_files_to_github():
    """group_check = local (ORCH-1124) cannot build the relay: a group on the relay path is checked on GitHub, where
    the flows run. Every tracked file is on both lists or on neither (relay/ was GitHub only before)."""
    light = _light()
    hit = [_glob_re(g) for g in _globs()]
    w2w = re.compile("^(relay/|" + light.W2W + ")")
    files = subprocess.run(["git", "ls-files", "-z"], capture_output=True, text=True, check=True, cwd=ROOT).stdout
    files = [f for f in files.split("\0") if f] + [".github/workflows/e2e-w2w.yml", "workspace/src/orch/chat_new.py"]
    assert len(files) > 1000
    differ = [f for f in files if bool(w2w.match(f)) != any(r.match(f) for r in hit)]
    assert not differ, differ[:10]
    for f in ("workspace/src/orch/relay.py", "workspace-addons/automation/src/orch_automation/loop.py"):
        assert light.github_only(["docs/x.md", f]) == [f], f


def test_the_workflow_is_one_read_only_matrix_with_no_secrets_and_no_phone_walk():
    head, body = W2W.split("\njobs:\n", 1)
    assert head.endswith("\non:\n  workflow_call:\npermissions:\n  contents: read")  # called only; reads the code
    assert "secrets" not in W2W.replace("no secrets", "") and "${{ inputs" not in W2W
    assert re.findall(r"^  ([a-z0-9-]+):\n", body, re.MULTILINE) == ["flows"]  # one job
    job = _job(W2W, "flows")
    assert "runs-on: ubuntu-latest" in job and "macos" not in W2W and "mobile.yml" not in W2W
    assert re.search(r"^    timeout-minutes: \d+", job, re.MULTILINE)
    assert 'e2e/run.sh ${{ matrix.flows }} --mode local | tee' in job
    assert "shell: bash" in job and "MSG-CHAT-UI +SKIP" in job  # a red run stays red through tee; no silent skip
    assert "uses: ./.github/actions/playwright-chromium" in job
    # the servers' build comes from the cache; only a run on develop writes it
    assert re.search(r"uses: Swatinem/rust-cache@[0-9a-f]{40}\s+#", job)
    assert "shared-key: e2e-w2w" in job
    # ORCH-6504: no link-time optimisation for these test servers, set on the whole job (the build step and run.sh)
    env = '\n    env:\n      CARGO_PROFILE_RELEASE_LTO: "off"\n      CARGO_PROFILE_RELEASE_CODEGEN_UNITS: "64"\n'
    assert env in job
    # the story run reads this cache: the settings are part of its key
    assert env in _job((WF / "e2e-story.yml").read_text(encoding="utf-8"), "story")
    # three parts read the cache, only the first writes it
    assert "save-if: ${{ github.ref == 'refs/heads/develop' && matrix.part == 1 }}" in job


def _parts() -> list[list[str]]:
    found = re.findall(r"^          - part: (\d+)\n            flows: (\S+)$", _job(W2W, "flows"), re.MULTILINE)
    assert [n for n, _ in found] == ["1", "2", "3"], found
    return [flows.split(",") for _, flows in found]


def test_every_flow_runs_in_exactly_one_part():
    ran = [f for part in _parts() for f in part]
    assert sorted(ran) == sorted(FLOWS + CHAT + CLICK + FANOUT + HARD)  # none missing, none twice, none new
    first = _parts()[0]
    assert first.index("MSG-C") < first.index("MSG-F")  # F needs the standing allow C gives
    # a new flow cannot be forgotten: every MSG scenario is in a part, or named here with why not
    elsewhere = {"MSG-I", "MSG-J", "MSG-M", "MSG-MOVE", "MSG-WEB-APP", "MSG-STORY",
                 "MSG-SIM", "MSG-IN1", "MSG-IN2", "MSG-IN3", "MSG-IN4", "MSG-IN5", "MSG-IN6",
                 "MSG-IN7"}  # nightly or by hand
    registered = {m for p in (ROOT / "e2e").glob("scenarios_*.py")
                  for m in re.findall(r'scenario\("(MSG-[A-Z0-9-]+)"', p.read_text(encoding="utf-8"))}
    assert registered == set(ran) | elsewhere, registered ^ (set(ran) | elsewhere)


def test_a_flow_in_a_browser_runs_in_the_part_that_installs_it():
    """ORCH-6736: MSG-GROUP-WEB stood in part 1, which installs no browser, and died there while loading Playwright."""
    job = _job(W2W, "flows")
    part = re.search(r"playwright-chromium\n\s+if: matrix\.part == (\d)", job)
    assert part
    for flow in ("MSG-CHAT-UI", "MSG-GROUP-WEB"):
        assert flow in _parts()[int(part.group(1)) - 1], flow
        assert f"{flow} +SKIP" in job, flow  # a skipped browser flow turns the job red


def test_no_two_scenarios_share_an_id():
    """#6956: two flows were called MSG-O; the second took the place of the first, which never ran."""
    ids = Counter(
        m
        for p in (ROOT / "e2e").glob("scenarios_*.py")
        for m in re.findall(r'^@\w*scenario\("([^"]+)"', p.read_text(encoding="utf-8"), re.MULTILINE)
    )
    assert len(ids) > 100 and [s for s, n in ids.items() if n > 1] == []
    spec = importlib.util.spec_from_file_location("e2e_lib_ids", ROOT / "e2e" / "lib.py")
    lib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lib)
    first = lib.scenario("MSG-O")(lambda e: "first")
    with pytest.raises(ValueError, match="two scenarios are called MSG-O"):
        lib.scenario("MSG-O")(lambda e: "second")
    assert lib.REGISTRY["MSG-O"]["fn"] is first


def test_the_flows_exist_and_run_sh_builds_the_relay_for_them():
    text = (ROOT / "e2e" / "scenarios_w2w.py").read_text(encoding="utf-8")
    for s in FLOWS + CHAT + CLICK:
        assert f'@scenario("{s}", local_only=True)' in text, s
    fan = (ROOT / "e2e" / "scenarios_fanout.py").read_text(encoding="utf-8")
    for s in FANOUT:
        assert f'@fan_scenario("{s}")' in fan, s
    hard = (ROOT / "e2e" / "scenarios_hard.py").read_text(encoding="utf-8")
    for s in HARD:
        assert f'@fan_scenario("{s}")' in hard, s
    assert "|M*|" in (ROOT / "e2e" / "run.sh").read_text(encoding="utf-8")  # MSG-A,...: publish and relay are built


def test_the_phone_walk_stays_nightly_and_by_hand():
    phone = (WF / "w2w-phone.yml").read_text(encoding="utf-8")
    on = phone.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "workflow_dispatch:" in on and "pull_request" not in on and "workflow_call" not in on
    # nightly: no cron since ORCH-3132 (GitHub fired it 7-9 h late); an orch repeat runs it with nightly=true
    assert "schedule:" not in on and "      nightly:\n" in on and "'w2w-phone (nightly)'" in phone
    # ci.yml names it only in the job that the ci nightly uses to start it (ORCH-3909), never for a pull request
    start = CI.index("\n  nightlies:\n") + 1
    nightlies = CI[start : start + re.search(r"\n  [a-z-]+:\n", CI[start:]).start()]  # up to the next job
    assert "if: inputs.nightly && github.ref == 'refs/heads/develop'" in nightlies
    assert "w2w-phone.yml" not in CI.replace(nightlies, "") and "w2w: true" not in CI


def test_the_docs_table_has_the_row():
    doc = (ROOT / "docs" / "ci-checks.md").read_text(encoding="utf-8")
    row = next(r for r in doc.splitlines() if r.startswith("| workspace-to-workspace flows"))
    cells = [c.strip() for c in row.strip("|").split("|")]
    assert "ORCH-2552" in cells[0] and "MSG-A to MSG-G" in cells[0]
    assert cells[1].startswith("required") and cells[2].startswith("required")  # pull request, queue group
    assert "also when proven" in cells[3]  # push to develop
