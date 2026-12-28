"""scripts/gen_fleet_releases.py: the list holds only checksums of programs that were downloaded and matched."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from orch_fleet import pinned, releases
from orch_fleet.fleetfile import ARCHES

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "gen_fleet_releases.py"
VERSIONS = {"relay": "9.1.0", "publish": "9.2.0", "kiri": "9.3.0"}


@pytest.fixture
def gen():
    spec = importlib.util.spec_from_file_location("gen_fleet_releases", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Web(pinned.System):
    def __init__(self):
        self.files = {}
        for n, v in VERSIONS.items():
            for a in ARCHES:
                url, sums, name = pinned.source(n, v, a)
                self.files[url] = f"{n} {a}".encode()
                line = f"{hashlib.sha256(self.files[url]).hexdigest()}  {name}\n".encode()
                self.files[sums] = self.files.get(sums, b"") + line
            self.files[f"{pinned.RELEASES}/{n}-latest/{n}-latest.json"] = json.dumps({"version": v}).encode()

    def fetch(self, url, dest, max_bytes=0):
        Path(dest).write_bytes(self.files[url])


def test_writes_the_newest_then_check_agrees(gen, tmp_path):
    out = tmp_path / "releases.json"
    assert gen.main(["--kiri", "9.3.0"], Web(), out) == 0
    data = releases.load(out)
    assert {n: data[n]["version"] for n in VERSIONS} == VERSIONS
    assert data["relay"]["sha256"]["aarch64"] == hashlib.sha256(b"relay aarch64").hexdigest()
    assert gen.main(["--check"], Web(), out) == 0  # Kiri stays at the version of the list
    out.write_text(out.read_text().replace("9.1.0", "9.0.0"))
    assert gen.main(["--check"], Web(), out) == 1


def test_a_program_that_differs_from_its_release_list_writes_nothing(gen, tmp_path, capsys):
    web = Web()
    web.files[pinned.source("publish", "9.2.0", "x86_64")[0]] = b"changed"
    out = tmp_path / "releases.json"
    assert gen.main(["--kiri", "9.3.0"], web, out) == 2
    assert "does not match" in capsys.readouterr().err and not out.exists()
