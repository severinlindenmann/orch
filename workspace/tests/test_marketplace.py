"""ORCH-4319: orch's own marketplace index (marketplace/orch-marketplace.toml -> orch/marketplace.json).
Every add-on orch ships has a tier (Built in / From orch) and a reason; `orch addon list` shows the tier."""

import importlib.util
import json
from pathlib import Path

import pytest

from orch import addons

ROOT = Path(__file__).resolve().parents[2]


def _gen():
    script = ROOT / "scripts" / "gen_shipped_addons.py"
    spec = importlib.util.spec_from_file_location("gen_shipped_addons", script)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    return gen


def test_every_shipped_addon_has_a_tier_and_a_why():
    want = set(addons.SHIPPED_ADDONS) | set(addons.CORE_ADDONS)
    assert want and set(addons.MARKETPLACE) == want
    for name in want:
        t = addons.tier_of(name)
        assert t["tier"] in ("built-in", "orch") and t["why"], name


def test_the_one_rule_for_built_in():
    """Built in = the helper loop or safety needs it (concept section 9); relay and publish are in the
    package."""
    built_in = {n for n in addons.MARKETPLACE if addons.tier_of(n)["tier"] == "built-in"}
    assert built_in == {
        *("dashboard", "focus", "automation", "lessons", "monitor"),
        *("usage", "skills", "relay", "publish"),
    }
    assert addons.tier_of("sync")["suggested"] is True
    assert addons.tier_of("no-such-addon") == {}


def test_index_file_is_current():
    gen = _gen()
    assert gen.MARKET.read_text(encoding="utf-8") == gen.render_market(), (
        "workspace/src/orch/marketplace.json is out of date: run python3 scripts/gen_shipped_addons.py"
    )


def test_index_refuses_a_missing_or_wrong_addon(tmp_path, monkeypatch):
    gen = _gen()
    real = gen.INDEX.read_text(encoding="utf-8")
    bad = tmp_path / "orch-marketplace.toml"
    monkeypatch.setattr(gen, "INDEX", bad)
    cut = real.split("[[addon]]")
    bad.write_text("[[addon]]".join(c for c in cut if 'name = "factory"' not in c), encoding="utf-8")
    with pytest.raises(SystemExit, match="add factory"):
        gen.market()
    bad.write_text(real.replace('tier = "orch"', 'tier = "store"', 1), encoding="utf-8")
    with pytest.raises(SystemExit, match="tier 'store'"):
        gen.market()
    bad.write_text(real + '\n[[addon]]\nname = "printer"\npath = "marketplace"\ntier = "orch"\nwhy = "x"\n')
    with pytest.raises(SystemExit, match="printer is not an add-on orch ships"):
        gen.market()


def test_list_shows_the_tier(proj, run, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    from test_addons import make_addon

    make_addon(repo / "workspace-addons", name="factory")
    make_addon(repo / "workspace-addons", name="focus")
    monkeypatch.setenv("ORCH_REPO", str(repo))
    monkeypatch.setattr(addons, "_entry_points", lambda: {})
    monkeypatch.setattr(addons, "preview_builtin", lambda n: pytest.fail("no network in list"))
    rows = {r["name"]: r for r in json.loads(run("addon", "list", "--json")[1])}
    assert rows["factory"]["tier"] == "orch" and rows["factory"]["tier_why"]
    assert rows["focus"]["tier"] == "built-in"
    text = run("addon", "list")[1]

    def words(name: str) -> list[str]:
        return next(x for x in text.splitlines() if x.strip().startswith(name)).split()[1:3]

    assert words("factory") == ["From", "orch"]
    assert words("focus") == ["Built", "in"]


def test_a_folder_addon_has_no_tier():
    row = addons._row("factory", {**_manifest(), "recommended": False}, "/some/folder", True, True, False)
    assert row["tier"] is None and row["tier_why"] == ""
    row = addons._row("factory", {**_manifest(), "recommended": False}, "built-in", True, True, False)
    assert row["tier"] == "orch"


def _manifest() -> dict:
    return {
        "version": "0.1.0",
        "description": "x",
        "ticket_view": None,
        "background": False,
        "ticket_links": [],
        "ticket_fields_section": None,
        "acts": {},
    }
