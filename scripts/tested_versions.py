#!/usr/bin/env python3
"""workspace/tested-versions.txt: the package versions CI tests orch with, one per line (ORCH-5187).

install.sh, install.ps1 and `orch update` hand it to uv, so a computer gets these versions, not whatever is
newest on PyPI that day. Made from the lock files: workspace/uv.lock first, then packages only a built-in
add-on needs. After a change to a lock file run:
  uv run --no-project --python 3.13 python scripts/tested_versions.py
"""

import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "workspace" / "tested-versions.txt"
HEAD = "# Made by scripts/tested_versions.py from the uv.lock files. Do not edit.\n"


def _locked(lock: Path) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for p in tomllib.loads(lock.read_text(encoding="utf-8"))["package"]:
        if "registry" in p.get("source", {}):
            out.setdefault(p["name"], set()).add(p["version"])
    return out


def text(root: Path = ROOT) -> str:
    core = _locked(root / "workspace" / "uv.lock")
    addons: dict[str, set[str]] = {}
    for lock in sorted((root / "workspace-addons").glob("*/uv.lock")):
        for name, versions in _locked(lock).items():
            addons.setdefault(name, set()).update(versions)
    # The add-ons run in orch's own environment: the core's version wins. A package only add-ons have, with
    # several versions, was not tested at one version, so it is not held.
    both = {**{n: v for n, v in addons.items() if n not in core}, **core}
    return HEAD + "".join(f"{n}=={min(v)}\n" for n, v in sorted(both.items()) if len(v) == 1)


if __name__ == "__main__":
    OUT.write_text(text(), encoding="utf-8", newline="\n")
    print(f"wrote {OUT}")
    sys.exit(0)
