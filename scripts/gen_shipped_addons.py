#!/usr/bin/env python3
"""Generate workspace/src/orch/shipped_addons.json: the parsed manifest of every shipped add-on
(every folder of workspace-addons/), read from workspace-addons/<name>/src/<pkg>/orch-addon.toml with the same parser orch
uses. It lets `orch addon list` show what orch ships on a normal install (no source folder, no network).
Run it after any change to a shipped add-on's manifest:  python3 scripts/gen_shipped_addons.py
It also writes workspace/src/orch/marketplace.json from marketplace/orch-marketplace.toml (ORCH-4319): the
tier and the reason of every add-on orch ships. An index that misses a shipped add-on, names one orch does
not ship, or has an unknown tier is refused.
`--check` only compares and exits 1 when a committed file is out of date."""

import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "workspace" / "src"))
OUT = ROOT / "workspace" / "src" / "orch" / "shipped_addons.json"
INDEX = ROOT / "marketplace" / "orch-marketplace.toml"
MARKET = ROOT / "workspace" / "src" / "orch" / "marketplace.json"
TIERS = ("built-in", "orch")


def build() -> dict:
    from orch import addons, fields

    out = {}
    for name in sorted(d.name for d in (ROOT / "workspace-addons").iterdir() if (d / "src").is_dir()):
        if not list((ROOT / "workspace-addons" / name).glob("src/*/orch-addon.toml")):
            continue  # a package no workspace can turn on yet
        m = addons.folder_manifest(ROOT / "workspace-addons" / name)
        m = dict(m)
        where = m.pop("dir")  # the manifest's own folder: its schema files sit next to it
        # the ticket fields need the add-on's schema file, which a normal install does not have: keep the result
        m["ticket_fields_section"] = fields.section({**m, "dir": where})
        out[name] = m
    return out


def render() -> str:
    return json.dumps(build(), indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def market(shipped: list[str] | None = None) -> dict:
    """{name: {tier, why, suggested?}} from the marketplace index; SystemExit with the reason when wrong."""
    from orch import addons

    data = tomllib.loads(INDEX.read_text(encoding="utf-8"))
    if data.get("schema") != "orch.marketplace/1":
        sys.exit(f"{INDEX.name}: schema must be orch.marketplace/1")
    want = set(shipped if shipped is not None else build()) | set(addons.CORE_ADDONS)
    out = {}
    for e in data.get("addon") or []:
        name, tier, why = e.get("name"), e.get("tier"), str(e.get("why") or "").strip()
        if name in out:
            sys.exit(f"{INDEX.name}: {name} is listed twice")
        if name not in want:
            sys.exit(f"{INDEX.name}: {name} is not an add-on orch ships")
        if tier not in TIERS:
            sys.exit(f"{INDEX.name}: {name} has tier {tier!r}; use one of {', '.join(TIERS)}")
        if not why or len(why) > 120:
            sys.exit(f"{INDEX.name}: {name} needs a why of one short line")
        if not (ROOT / str(e.get("path") or "")).is_dir():
            sys.exit(f"{INDEX.name}: {name} has no folder at {e.get('path')!r}")
        extra = {"suggested": True} if e.get("suggested") is True else {}
        out[name] = {"tier": tier, "why": why, **extra}
    missing = sorted(want - set(out))
    if missing:
        sys.exit(f"{INDEX.name}: add {', '.join(missing)} with a tier and a why")
    return out


def render_market(shipped: list[str] | None = None) -> str:
    return json.dumps(market(shipped), indent=1, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    text = render()
    mtext = render_market(list(json.loads(text)))
    if "--check" in sys.argv:
        same = OUT.read_text(encoding="utf-8") == text
        same = same and MARKET.is_file() and MARKET.read_text(encoding="utf-8") == mtext
        sys.exit(0 if same else 1)
    OUT.write_text(text, encoding="utf-8")
    MARKET.write_text(mtext, encoding="utf-8")
    print("ok", OUT.relative_to(ROOT), MARKET.relative_to(ROOT))
