#!/usr/bin/env python3
"""Write the list of checksums the fleet add-on ships (workspace-addons/fleet/src/orch_fleet/releases.json, ORCH-4543):
the relay, publish and Kiri versions `orch server setup` installs when it is run with flags, with the SHA-256 of each
program per processor.

    cd workspace-addons/fleet && uv run python ../../scripts/gen_fleet_releases.py [--relay 0.4.0] [--publish 0.3.3] [--kiri 0.3.3]

Run it after a relay or publish release and send the changed file as a pull request. Without a version it takes the
newest relay and publish release and keeps the Kiri version of the list (a new Kiri is tried on a test server first).
Every program is downloaded and its checksum compared with the release's own list: the file never holds a number
nobody checked. `--check` writes nothing and exits 1 when the committed list says something else."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "workspace-addons" / "fleet" / "src"))

from orch_fleet import pinned, releases
from orch_fleet.fleetfile import ARCHES, VERSION_RE, Refused


def newest(service: str, sysm) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "latest.json"
        sysm.fetch(f"{pinned.RELEASES}/{service}-latest/{service}-latest.json", f, 1024 * 1024)
        try:
            version = json.loads(f.read_text(encoding="utf-8"))["version"]
        except (ValueError, KeyError, TypeError):
            version = None
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise Refused(f"{service}-latest.json names no version. Give one with --{service}.")
    return version


def checked_sum(name: str, version: str, arch: str, sysm) -> str:
    """The SHA-256 of one program: downloaded, and the same as in the release's own list."""
    url, sums_url, filename = pinned.source(name, version, arch)
    with tempfile.TemporaryDirectory() as tmp:
        sums, got = Path(tmp) / "sums", Path(tmp) / "program"
        sysm.fetch(sums_url, sums, 1024 * 1024)
        listed = pinned._sums_line(sums.read_text(encoding="utf-8", errors="replace"), filename)
        sysm.fetch(url, got)
        if listed is None or pinned.sha256_file(got) != listed:
            raise Refused(
                f"{filename} of {name} {version} does not match the release's own list. Nothing was written."
            )
    return listed


def build(versions: dict[str, str], sysm) -> dict:
    jobs = [(n, a) for n in releases.NAMES for a in ARCHES]
    with ThreadPoolExecutor(len(jobs)) as pool:
        sums = dict(
            zip(jobs, pool.map(lambda j: checked_sum(j[0], versions[j[0]], j[1], sysm), jobs), strict=True)
        )
    return {
        "schema": releases.SCHEMA,
        **{n: {"version": versions[n], "sha256": {a: sums[n, a] for a in ARCHES}} for n in releases.NAMES},
    }


def main(argv: list[str] | None = None, sysm=None, out: Path = releases.FILE) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for n in releases.NAMES:
        ap.add_argument(f"--{n}", metavar="VERSION")
    ap.add_argument("--check", action="store_true", help="only compare with the committed list")
    args = ap.parse_args(argv)
    sysm = sysm or pinned.System()
    try:
        versions = {n: getattr(args, n) or (newest(n, sysm) if n != "kiri" else releases.load(out)["kiri"]["version"])
                    for n in releases.NAMES}  # fmt: skip
        text = json.dumps(build(versions, sysm), indent=1) + "\n"
    except Refused as e:
        print(f"Refused: {e}", file=sys.stderr)
        return 2
    said = ", ".join(f"{n} {v}" for n, v in versions.items())
    if args.check:
        same = out.is_file() and out.read_text(encoding="utf-8") == text
        print(f"{out.name} is up to date: {said}" if same else f"{out.name} is out of date. Newest: {said}")
        return 0 if same else 1
    out.write_text(text, encoding="utf-8")
    print(f"Wrote {out.name}: {said}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
