"""The ci nightly is started by orch, not by GitHub's schedule (ORCH-3132, like e2e in ORCH-2792).

GitHub created the 01:00 UTC run 7-9 h late on most days and not at all on 3 Dec, so ci.yml has no
cron; an orch repeat runs `gh workflow run ci.yml -f nightly=true`. That manual run must do what the
scheduled one did: every place that asks for a schedule run also takes the nightly input. Plain text
over the workflow file (no YAML package), like test_ci_queue_skip.py.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
ON = CI[CI.index("\non:\n") : CI.index("\nconcurrency:")]


def test_ci_has_no_cron_and_a_nightly_input():
    assert "schedule:" not in ON and "cron:" not in ON
    assert re.search(
        r"^      nightly:\n        description: .+\n        type: boolean\n        default: false$",
        ON,
        re.MULTILINE,
    )


def test_the_nightly_run_is_named_so_the_development_expert_reads_it():
    # devexpert.NIGHTLY = "(nightly)": a manual run with it in its name counts as the nightly
    assert "run-name: ${{ inputs.nightly && 'ci (nightly)' || github.workflow }}${{ inputs.keeper_id" in CI


def test_every_schedule_check_also_takes_the_nightly_input():
    yes = CI.count("github.event_name == 'schedule'")
    assert yes >= 5  # workspace, windows, mobile, clock, brand
    assert yes == CI.count("(github.event_name == 'schedule' || inputs.nightly)")
    # the paths filter and the changes base are skipped for the nightly, as for a schedule run
    assert "if: github.event_name != 'schedule' && !inputs.nightly\n        uses: dorny/paths-filter" in CI
    assert "(github.event_name == 'workflow_dispatch' && !inputs.nightly)" in CI


def test_the_route_steps_see_the_nightly_as_a_schedule_run():
    assert CI.count("EVENT: ${{ inputs.nightly && 'schedule' || github.event_name }}") == 2


def test_the_nightly_runs_no_more_add_on_suites_than_the_schedule_did():
    # the schedule never matched the manual run's Mac clause of the add-on suites; the nightly input must not either
    assert "(github.event_name == 'workflow_dispatch' && !inputs.nightly && needs.route.outputs.where == 'mac')" in CI


def test_the_ci_nightly_starts_the_other_nightlies_without_a_cron():
    # ORCH-3909: their own orch scripts were never allowed, so the allowed ci-nightly run starts them
    start = CI.index("\n  nightlies:\n") + 1
    job = CI[start : start + re.search(r"\n  [a-z-]+:\n", CI[start:]).start()]  # up to the next job
    assert "if: inputs.nightly && github.ref == 'refs/heads/develop'" in job
    assert "actions: write" in job
    assert "for w in quarantine.yml perf.yml w2w-phone.yml known-flaws.yml; do" in job
    assert "-f nightly=true" in job
    for name in ("quarantine", "perf", "w2w-phone", "known-flaws"):
        wf = (ROOT / ".github" / "workflows" / f"{name}.yml").read_text()
        on = wf[wf.index("\non:\n") :]
        assert "cron:" not in on.split("\njobs:")[0]
        assert re.search(r"^      nightly:\n", on, re.MULTILINE), name


def test_the_ignored_real_engine_and_companion_tests_run_in_the_nightly():
    # ORCH-5030: they were skipped without a word everywhere; every ignored Rust test of publish and relay runs here,
    # but for the two that need an outside account (a Deepgram key, an S3 store; those stop with an error without it)
    # and the delivery time measurement, which prints numbers and checks nothing (ORCH-5031)
    start = CI.index("\n  real-parts:\n") + 1
    job = CI[start : start + re.search(r"\n  [a-z-]+:\n", CI[start:]).start()]
    assert "uses: ./.github/workflows/real-parts.yml" in job
    assert "(github.event_name == 'schedule' || inputs.nightly)" in job
    # the final check of the run: the one job that needs every other job
    assert "real-parts" in max(re.findall(r"^    needs: \[(.*)\]$", CI, re.MULTILINE), key=len)
    wf = (ROOT / ".github" / "workflows" / "real-parts.yml").read_text()
    runs = {
        "publish/src/runner.rs": "cargo test --lib make_deletable -- --ignored",
        "publish/tests/container.rs": "cargo test --test container -- --ignored",
        "relay/tests/mac_companion.rs": "cargo test --test mac_companion -- --ignored",
        "relay/tests/mcp_shared_door.rs": "cargo test --test mcp_shared_door -- --ignored",
    }
    by_hand = {"relay/tests/speech.rs", "publish/tests/bigfiles.rs", "relay/tests/delivery_time.rs"}
    found = {
        p.relative_to(ROOT).as_posix()
        for part in ("publish", "relay")
        for d in ("src", "tests")
        for p in (ROOT / part / d).rglob("*.rs")
        if "#[ignore" in p.read_text(encoding="utf-8")
    }
    assert found == set(runs) | by_hand
    for command in runs.values():
        assert command in wf
