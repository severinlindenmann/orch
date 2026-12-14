"""tf_certs.py revokes only the Apple Development certificate a TestFlight run made (ORCH-4121).

Release 83 failed in archive signing because every CI run left a "Created via API" development certificate behind and
the account reached its limit. These tests drive the script with a fake App Store Connect: no network, no key.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mobile" / "scripts"))
_spec = importlib.util.spec_from_file_location("tf_certs", ROOT / "mobile" / "scripts" / "tf_certs.py")
tfc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tfc)


def cert(i, kind="DEVELOPMENT", name="Created via API"):
    return {"id": i, "attributes": {"certificateType": kind, "displayName": name}}


class FakeASC:
    def __init__(self, certs, delete_err=None):
        self.certs = list(certs)
        self.delete_err = delete_err or {}
        self.deleted = []

    def __call__(self, m, p, b=None):
        if m == "GET" and p.startswith("/v1/certificates?"):
            return {"data": list(self.certs)}
        if m == "DELETE" and p.startswith("/v1/certificates/"):
            i = p.rsplit("/", 1)[1]
            if i in self.delete_err:
                return self.delete_err[i]
            self.deleted.append(i)
            self.certs = [c for c in self.certs if c["id"] != i]
            return {}
        raise AssertionError((m, p))


MINE = [
    cert("own1", name="Severin Lindenmann"),
    cert("devid", kind="DEVELOPER_ID_APPLICATION_G2", name="Severin Lindenmann"),
    cert("dist", kind="DISTRIBUTION", name="Created via API"),
]


def test_revoke_new_takes_only_the_certificate_this_run_made(tmp_path):
    asc = FakeASC(MINE + [cert("old1"), cert("old2", kind="IOS_DEVELOPMENT")])
    snap = tmp_path / "before.txt"
    tfc.snapshot(asc, snap)
    assert set(snap.read_text().split()) == {"old1", "old2"}
    asc.certs.append(cert("run1"))  # the archive made one
    tfc.revoke_new(asc, snap)
    assert asc.deleted == ["run1"]


def test_revoke_new_with_nothing_new_revokes_nothing(tmp_path):
    asc = FakeASC(MINE + [cert("old1")])
    snap = tmp_path / "before.txt"
    tfc.snapshot(asc, snap)
    tfc.revoke_new(asc, snap)
    assert asc.deleted == []


def test_revoke_new_stops_when_too_many_appeared(tmp_path):
    asc = FakeASC(MINE)
    snap = tmp_path / "before.txt"
    tfc.snapshot(asc, snap)
    asc.certs += [cert(f"n{i}") for i in range(tfc.MAX_NEW + 1)]
    with pytest.raises(tfc.asc.Fail, match="none revoked"):
        tfc.revoke_new(asc, snap)
    assert asc.deleted == []


def test_prune_revokes_every_ci_development_certificate_and_nothing_else():
    asc = FakeASC(MINE + [cert("old1"), cert("old2", kind="IOS_DEVELOPMENT")])
    tfc.prune(asc)
    assert sorted(asc.deleted) == ["old1", "old2"]
    assert {c["id"] for c in asc.certs} == {"own1", "devid", "dist"}


def test_already_gone_is_fine_other_errors_fail():
    asc = FakeASC([cert("gone"), cert("stuck")], delete_err={"gone": {"err": 404}, "stuck": {"err": 409}})
    with pytest.raises(tfc.asc.Fail, match="stuck"):
        tfc.prune(asc)


def test_refused_key_says_so():
    def call(m, p, b=None):
        return {"err": 401, "body": ""}
    with pytest.raises(tfc.asc.Fail, match="refused the key"):
        tfc.ci_certs(call)


def test_main_exits_with_the_message(tmp_path):
    def call(m, p, b=None):
        return {"err": 500, "body": "boom"}
    with pytest.raises(SystemExit, match="listing the certificates failed"):
        tfc.main(["tf_certs.py", "snapshot", str(tmp_path / "s.txt")], call=call)
    with pytest.raises(SystemExit):
        tfc.main(["tf_certs.py", "nope"], call=call)


def test_more_than_one_page_stops():
    def call(m, p, b=None):
        return {"data": [cert("a")], "links": {"next": "x"}}
    with pytest.raises(tfc.asc.Fail, match="one page"):
        tfc.ci_certs(call)
