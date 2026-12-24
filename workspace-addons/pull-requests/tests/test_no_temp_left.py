"""ORCH-5596: a replace that fails (Windows: another program holds the file) leaves no temp file in the folder."""

import pytest

from orch import procs

from orch_pull_requests import broken, checks, store, switch

PREFIXES = (".queue-", ".groups-", ".blocked-", ".checks-", ".switch-", ".broken-", ".tmp-")


def _busy(*a, **k):
    raise PermissionError(5, "Access is denied")


WRITERS = {
    "queue": lambda ws: store._write(ws, [{"url": "https://github.com/acme/app/pull/1", "state": "waiting"}]),
    "groups": lambda ws: store.change_group(ws, "acme/app", "group-1", url=None),
    "blocked": lambda ws: store.set_block(ws, "acme/app", "develop", {"checks": ["unit"], "groups": []}),
    "checks": lambda ws: checks._write(ws, {"a": 1}),
    "switch": lambda ws: switch._write_seen(ws, {"a": 1}),
    "broken": lambda ws: broken.write(ws, {"a": 1}),
}


@pytest.mark.parametrize("name", sorted(WRITERS))
def test_failed_replace_leaves_no_temp_file(ws, monkeypatch, name):
    monkeypatch.setattr(procs, "replace", _busy)
    with pytest.raises(PermissionError):
        WRITERS[name](ws)
    d = store.folder(ws)
    assert [p.name for p in d.iterdir() if p.name.startswith(PREFIXES)] == []


@pytest.mark.parametrize("name", sorted(WRITERS))
def test_the_write_still_lands(ws, name):
    WRITERS[name](ws)
    d = store.folder(ws)
    assert [p.name for p in d.iterdir() if p.name.startswith(PREFIXES)] == []
    assert any(p.suffix == ".json" and p.stat().st_size for p in d.iterdir())
