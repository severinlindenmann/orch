"""tf_certs.py revokes only the Apple Development certificate a TestFlight run made (ORCH-4121).

Release 83 failed in archive signing because every CI run left a "Created via API" development certificate behind and
the account reached its limit. These tests drive the script with a fake App Store Connect: no network, no key.
"""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mobile" / "scripts"))
_spec = importlib.util.spec_from_file_location("tf_certs", ROOT / "mobile" / "scripts" / "tf_certs.py")
tfc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tfc)


MANAGEMENT = "7362C31A79CF999EF8065B94EAEF4218"


def sn(i):
    """A made-up serial number per certificate id."""
    return i.encode().hex().upper()


def cert(i, kind="DEVELOPMENT", name="Created via API", serial=None):
    return {"id": i, "attributes": {"certificateType": kind, "displayName": name,
                                    "serialNumber": sn(i) if serial is None else serial,
                                    "expirationDate": "2027-12-31T00:00:00.000+00:00"}}


def keychain(*ids):
    """What the build Mac's keychain holds, instead of asking macOS."""
    return lambda: {sn(i) for i in ids}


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


def snapshot_of(asc, tmp_path):
    snap = tmp_path / "before.txt"
    tfc.snapshot(asc, snap)
    return snap


def test_revoke_new_takes_only_the_certificate_this_run_made(tmp_path):
    asc = FakeASC(MINE + [cert("old1"), cert("old2", kind="IOS_DEVELOPMENT")])
    snap = snapshot_of(asc, tmp_path)
    assert set(snap.read_text().split()) == {"old1", "old2"}
    asc.certs.append(cert("run1"))  # the archive made one
    tfc.revoke_new(asc, snap, keychain("run1"))
    assert asc.deleted == ["run1"]


def test_revoke_new_leaves_a_certificate_someone_else_made_during_the_run(tmp_path):
    asc = FakeASC(MINE)
    snap = snapshot_of(asc, tmp_path)
    asc.certs += [cert("run1"), cert("theirs")]
    tfc.revoke_new(asc, snap, keychain("run1"))
    assert asc.deleted == ["run1"]


def test_revoke_new_leaves_and_names_new_ones_that_are_not_in_the_keychain(tmp_path, capsys):
    asc = FakeASC(MINE)
    snap = snapshot_of(asc, tmp_path)
    asc.certs.append(cert("theirs"))
    tfc.revoke_new(asc, snap, keychain())
    out = capsys.readouterr().out
    assert sn("theirs") in out and "::warning::" in out and "Do not revoke" in out
    assert asc.deleted == []


def test_revoke_new_with_nothing_new_revokes_nothing(tmp_path):
    asc = FakeASC(MINE + [cert("old1")])
    snap = snapshot_of(asc, tmp_path)
    tfc.revoke_new(asc, snap, keychain("old1"))
    assert asc.deleted == []


def test_revoke_new_stops_when_too_many_appeared(tmp_path):
    asc = FakeASC(MINE)
    snap = snapshot_of(asc, tmp_path)
    ids = [f"n{i}" for i in range(tfc.MAX_NEW + 1)]
    asc.certs += [cert(i) for i in ids]
    with pytest.raises(tfc.asc.Fail, match="none revoked"):
        tfc.revoke_new(asc, snap, keychain(*ids))
    assert asc.deleted == []


@pytest.mark.parametrize("written", [MANAGEMENT, MANAGEMENT.lower(), "00" + MANAGEMENT])
def test_managements_certificate_is_never_revoked(tmp_path, written):
    asc = FakeASC(MINE)
    snap = snapshot_of(asc, tmp_path)
    asc.certs.append(cert("wda", serial=written))  # made during the run, and even in the keychain
    tfc.revoke_new(asc, snap, lambda: {MANAGEMENT})
    with pytest.raises(tfc.asc.Fail, match="never revoked"):
        tfc.prune(asc, [written])
    assert asc.deleted == []


def test_a_certificate_without_a_serial_is_left_alone(tmp_path):
    asc = FakeASC(MINE)
    snap = snapshot_of(asc, tmp_path)
    asc.certs.append(cert("blank", serial=""))
    tfc.revoke_new(asc, snap, lambda: {""})
    assert asc.deleted == []


def test_prune_without_serials_only_lists(capsys):
    asc = FakeASC(MINE + [cert("old1"), cert("wda", serial=MANAGEMENT)])
    tfc.prune(asc, [])
    out = capsys.readouterr().out
    assert asc.deleted == []
    assert sn("old1") in out and "2027-12-31" in out
    assert f"{MANAGEMENT}  expires 2027-12-31  (kept" in out
    assert sn("own1") not in out


def test_prune_revokes_only_the_named_ci_development_certificates():
    asc = FakeASC(MINE + [cert("old1"), cert("old2", kind="IOS_DEVELOPMENT"), cert("theirs")])
    tfc.prune(asc, [sn("old1"), sn("old2").lower()])
    assert sorted(asc.deleted) == ["old1", "old2"]


@pytest.mark.parametrize("bad", ["ABCDEF", sn("own1"), sn("dist")])
def test_prune_revokes_nothing_when_one_serial_is_not_a_ci_certificate(bad):
    asc = FakeASC(MINE + [cert("old1")])
    with pytest.raises(tfc.asc.Fail, match="nothing revoked"):
        tfc.prune(asc, [sn("old1"), bad])
    assert asc.deleted == []


def test_already_gone_is_fine_other_errors_fail():
    asc = FakeASC([cert("gone"), cert("stuck")], delete_err={"gone": {"err": 404}, "stuck": {"err": 409}})
    with pytest.raises(tfc.asc.Fail, match=sn("stuck")):
        tfc.prune(asc, [sn("gone"), sn("stuck")])


@pytest.mark.skipif(not shutil.which("openssl"), reason="no openssl")
def test_keychain_serials_reads_every_certificate_security_prints(tmp_path):
    pems, want = "-----BEGIN CERTIFICATE-----\nbm90IG9uZQ==\n-----END CERTIFICATE-----\n", set()  # unreadable: skipped
    for n in (0x7362C31A79CF999EF8065B94EAEF4218, 0x0A1B):
        out = tmp_path / f"{n}.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=t", "-days", "1",
                        "-set_serial", str(n), "-keyout", str(tmp_path / "k"), "-out", str(out)],
                       check=True, capture_output=True)
        pems += out.read_text()
        want.add(f"{n:X}")
    real = subprocess.run

    def run(cmd, **kw):
        if cmd[0] == "security":
            return subprocess.CompletedProcess(cmd, 0, pems, "")
        return real(cmd, **kw)

    assert tfc.keychain_serials(run) == want


def test_keychain_serials_fails_when_security_does():
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, "", "locked")
    with pytest.raises(tfc.asc.Fail, match="keychain"):
        tfc.keychain_serials(run)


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
