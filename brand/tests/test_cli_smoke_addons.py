"""The CLI smoke (e2e/ci/cli-smoke.sh) runs on Windows and macOS machines only, so an add-on that left orch showed
there first (ORCH-6143: it still added Context, gone since ORCH-4745). This reads the script on every pull request."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SMOKE = (ROOT / "e2e/ci/cli-smoke.sh").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github/workflows/cli-smoke.yml").read_text(encoding="utf-8")


def tiers() -> dict:
    ships = json.loads((ROOT / "workspace/src/orch/shipped_addons.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT / "workspace/src/orch/marketplace.json").read_text(encoding="utf-8"))
    return {n: market[n]["tier"] for n in ships}


def named(verb: str) -> set[str]:
    return set(re.findall(rf"^run_wait orch addon {verb} ([a-z][a-z-]*)", SMOKE, re.MULTILINE))


def test_the_smoke_uninstalls_an_addon_orch_ships_that_is_not_built_in():
    assert named("add") == named("remove") == named("uninstall") != set()
    assert {tiers().get(n) for n in named("add")} == {"orch"}


def test_the_smoke_expects_the_refusal_for_a_built_in_addon():
    (default,) = re.findall(r'^ADDON="\$\{1:-([a-z-]+)\}"', SMOKE, re.MULTILINE)
    (used,) = re.findall(r"cli-smoke\.sh ([a-z-]+)", WORKFLOW)
    assert {tiers().get(default), tiers().get(used)} == {"built-in"}
    assert '*"$ADDON is part of orch: you can turn it off, but not remove it."*' in SMOKE


def test_a_refused_step_shows_its_reason_before_the_smoke_ends():
    assert 'out="$("$@" 2>&1)" || rc=$?; echo "$out"' in SMOKE
