"""ORCH-2820: every relay and publish call says which orch version this workspace runs (X-Orch-Version)."""

from orch import net, updateinfo


def _fresh(monkeypatch, release, sha, ref="develop", origin=None):
    monkeypatch.setattr(net, "_VERSION", [])
    monkeypatch.setattr(updateinfo, "installed", lambda: {"release": release, "sha": sha})
    monkeypatch.setattr(updateinfo.addons, "ref", lambda: ref)
    monkeypatch.setattr(updateinfo, "origin_sha", lambda: origin)


def test_release_number_is_sent(monkeypatch):
    _fresh(monkeypatch, 33, "b2f532fbf884f9ed26c0f78ecc3ea8a852cbae83")
    h = net.auth_headers({"workspace": "ws_a", "token": "k"})
    assert h["X-Orch-Version"] == "33"
    assert h["X-Orch-Workspace"] == "ws_a"


def test_branch_and_commit_without_release(monkeypatch):
    _fresh(monkeypatch, None, "b2f532fbf884f9ed26c0f78ecc3ea8a852cbae83")
    assert net.orch_version_header() == "develop b2f532fb"


def test_git_install_without_recorded_commit_names_its_origin(monkeypatch):
    _fresh(monkeypatch, None, None, origin="b2f532fbf884f9ed26c0f78ecc3ea8a852cbae83")
    assert net.orch_version_header() == "develop b2f532fb"


def test_unreadable_install_still_calls(monkeypatch):
    monkeypatch.setattr(net, "_VERSION", [])

    def boom(**_):
        raise RuntimeError("no install file")

    monkeypatch.setattr(updateinfo, "current_label", boom)
    h = net.auth_headers({"workspace": "ws_a", "token": "k"})
    assert "X-Orch-Version" not in h
    assert h["Authorization"] == "Bearer k"


def test_odd_characters_and_length_are_cut(monkeypatch):
    _fresh(monkeypatch, None, "b2f532fbf884f9ed26c0f78ecc3ea8a852cbae83", ref="feat/é" + "x" * 80 + "\n")
    v = net.orch_version_header()
    assert len(v) <= 60
    assert all(" " <= ch <= "~" for ch in v)
