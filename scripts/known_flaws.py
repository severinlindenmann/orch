#!/usr/bin/env python3
"""Held package versions with a known flaw that a newer version fixes (ORCH-6325). No AI.

Installs get the versions in workspace/tested-versions.txt (the uv.lock files while that list is not there), so a
fix on PyPI reaches people only after the lock files change. This asks the public OSV database (api.osv.dev) about
every held version. Only package names and versions leave the computer. known-flaws.yml runs it every night; a red
run makes the release keeper open a ticket.

  uv run --no-project --python 3.13 --with packaging python scripts/known_flaws.py

Exit 0: nothing to do (a flaw without a fixed version is listed only). 1: a fix is there. 2: nothing was checked.
"""

import argparse
import json
import sys
import time
import tomllib
import urllib.request
from pathlib import Path

from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

API = "https://api.osv.dev/v1"
ROOT = Path(__file__).resolve().parents[1]
BATCH = 500  # OSV takes up to 1000 queries in one call
TRIES = 4


def held(root: Path) -> list[tuple[str, str]]:
    listed = root / "workspace" / "tested-versions.txt"
    if listed.is_file():
        lines = listed.read_text(encoding="utf-8").splitlines()
        return sorted(tuple(x.strip().split("==", 1)) for x in lines if "==" in x and not x.startswith("#"))
    out = set()
    for lock in [root / "workspace" / "uv.lock", *(root / "workspace-addons").glob("*/uv.lock")]:
        for p in tomllib.loads(lock.read_text(encoding="utf-8"))["package"]:
            if "registry" in p.get("source", {}):
                out.add((p["name"], p["version"]))
    return sorted(out)


def fetch(url: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    for left in reversed(range(TRIES)):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
                return json.load(r)
        except (OSError, ValueError):
            if not left:
                raise
            time.sleep(15 * (TRIES - left))


def _ids(versions: list[tuple[str, str]], get) -> list[list[str]]:
    """The flaw ids of each version, every page of them."""
    out: list[list[str]] = [[] for _ in versions]
    todo = [
        (i, {"package": {"ecosystem": "PyPI", "name": n}, "version": v}) for i, (n, v) in enumerate(versions)
    ]
    while todo:
        part, todo = todo[:BATCH], todo[BATCH:]
        results = get(f"{API}/querybatch", {"queries": [q for _, q in part]})["results"]
        for (i, q), res in zip(part, results, strict=True):
            out[i] += [v["id"] for v in res.get("vulns") or []]
            if res.get("next_page_token"):
                todo.append((i, {**q, "page_token": res["next_page_token"]}))
    return out


def fixed_in(flaw: dict, name: str, version: str) -> str | None:
    """The first fixed version above the held one, on the line of versions the held one is on."""
    have = Version(version)
    best = []
    for a in flaw.get("affected") or []:
        pkg = a.get("package") or {}
        if pkg.get("ecosystem") != "PyPI" or canonicalize_name(pkg.get("name", "")) != canonicalize_name(
            name
        ):
            continue
        for r in a.get("ranges") or []:
            if r.get("type") == "GIT":
                continue
            since = None
            for event in r.get("events") or []:
                try:
                    if "introduced" in event:
                        since = Version(event["introduced"])
                    elif "fixed" in event and since is not None and since <= have < Version(event["fixed"]):
                        best.append(event["fixed"])
                except InvalidVersion:
                    since = None
    return min(best, key=Version) if best else None


def check(versions: list[tuple[str, str]], get=fetch) -> tuple[list[tuple], list[tuple]]:
    """(fixable, open): [(name, version, id, fixed version)] and [(name, version, id)] with no fix yet. One flaw
    known under several ids (GHSA, PYSEC, CVE) is one line, fixable when any of them names a fixed version."""
    fixable, open_, seen = [], [], {}
    for (name, version), ids in zip(versions, _ids(versions, get), strict=True):
        flaws: list[tuple[set[str], str, str | None]] = []  # (names of the flaw, id shown, fixed version)
        for vid in sorted(set(ids)):
            if vid not in seen:
                seen[vid] = get(f"{API}/vulns/{vid}")
            flaw = seen[vid]
            if flaw.get("withdrawn"):
                continue
            names, shown, fix = {vid, *(flaw.get("aliases") or [])}, vid, fixed_in(flaw, name, version)
            for old in [f for f in flaws if f[0] & names]:
                flaws.remove(old)
                names |= old[0]
                if fix is None or (old[2] is not None and Version(old[2]) < Version(fix)):
                    shown, fix = old[1], old[2]
            flaws.append((names, shown, fix))
        for _, shown, fix in flaws:
            if fix:
                fixable.append((name, version, shown, fix))
            else:
                open_.append((name, version, shown))
    return fixable, open_


def main(argv: list[str] | None = None, get=fetch) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    versions = held(ap.parse_args(argv).root)
    if not versions:
        print("no held version was found, nothing was checked")
        return 2
    try:
        fixable, open_ = check(versions, get)
    except (OSError, ValueError, KeyError) as e:
        print(f"could not ask the OSV database, nothing was checked: {e}")
        return 2
    for name, version, vid, fix in fixable:
        print(f"{name} {version}: {vid}, fixed in {fix}  https://osv.dev/vulnerability/{vid}")
    for name, version, vid in open_:
        print(f"{name} {version}: {vid}, no fixed version yet (nothing to do)")
    if not fixable:
        print(f"{len(versions)} held versions asked: no known flaw with a fix")
    return 1 if fixable else 0


if __name__ == "__main__":
    sys.exit(main())
