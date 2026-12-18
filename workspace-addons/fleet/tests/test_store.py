import os
import stat
import sys

import pytest

from orch_fleet import store
from orch_fleet.fleetfile import Refused


def test_file_store_put_get(state_dir):
    s = store.FileStore()
    assert s.get("relay/admin-token") is None and not s.exists("relay/admin-token")
    assert s.put("relay/admin-token", "abc") == "changed"
    assert s.put("relay/admin-token", "abc") == "ok"
    assert s.get("relay/admin-token") == "abc"
    p = state_dir / "store" / "relay__admin-token"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    with pytest.raises(Refused, match="different value"):
        s.put("relay/admin-token", "xyz")
    assert s.put("relay/admin-token", "xyz", rotate=True) == "changed" and s.get("relay/admin-token") == "xyz"
    assert "rebuilt server" in s.warn


def test_bad_item_names(state_dir):
    for bad in ("../etc/passwd", "a/../../b", "", "with space"):
        with pytest.raises(Refused):
            store.FileStore().put(bad, "v")


def fake_store(tmp_path):
    """A store program: put reads the value on stdin, get prints it; it repeats its arguments on errors."""
    prog = tmp_path / "fakestore"
    db = tmp_path / "db"
    db.mkdir()
    prog.write_text(
        f"#!{sys.executable}\n"
        "import sys, pathlib\n"
        f"db = pathlib.Path({str(db)!r})\n"
        "cmd, name = sys.argv[1], sys.argv[2].replace('/', '__')\n"
        "if cmd == 'get':\n"
        "    p = db / name\n"
        "    if not p.exists(): sys.exit(3)\n"
        "    print(p.read_text())\n"
        "elif cmd == 'put':\n"
        "    v = sys.stdin.read()\n"
        "    if v == 'fail-me': print('error for value ' + v, file=sys.stderr); sys.exit(4)\n"
        "    (db / name).write_text(v)\n"
        "    (db / (name + '.argv')).write_text(' '.join(sys.argv))\n"
    )
    prog.chmod(0o700)
    return prog, db


def test_command_store_value_on_stdin_only(tmp_path):
    prog, db = fake_store(tmp_path)
    s = store.open_store(
        {"kind": "command", "get": [str(prog), "get", "{name}"], "put": [str(prog), "put", "{name}"]}
    )
    assert s.get("kunde-a/key") is None
    assert s.put("kunde-a/key", "s3cr3t-value") == "changed"
    assert s.get("kunde-a/key") == "s3cr3t-value"
    assert "s3cr3t-value" not in (db / "kunde-a__key.argv").read_text()
    assert s.put("kunde-a/key", "s3cr3t-value") == "ok"


def test_command_store_errors_never_show_output(tmp_path):
    prog, _ = fake_store(tmp_path)
    s = store.CommandStore([str(prog), "get", "{name}"], [str(prog), "put", "{name}"])
    with pytest.raises(store.StoreError) as e:
        s.put("item", "fail-me")
    assert "fail-me" not in str(e.value) and "exit 4" in str(e.value)


def test_command_store_missing_program():
    s = store.CommandStore(["/nonexistent/store", "get", "{name}"], ["/nonexistent/store", "put", "{name}"])
    with pytest.raises(store.StoreError, match="not installed"):
        s.put("item", "v")


def test_hex_text():
    assert store.to_text(bytes(range(4))) == "00010203"


def test_linked_item_is_refused_not_replaced(state_dir, tmp_path):
    s = store.FileStore()
    s.put("first", "v")
    target = tmp_path / "elsewhere"
    target.write_text("other")
    (state_dir / "store" / "linked").symlink_to(target)
    for call in (lambda: s.get("linked"), lambda: s.exists("linked"), lambda: s.put("linked", "x")):
        with pytest.raises(Refused, match="is a link"):
            call()
    assert target.read_text() == "other"


def test_plan_never_calls_the_store_program(capsys, tmp_path, sample_text):
    from orch_fleet.cli import main

    f = tmp_path / "fleet.yaml"
    f.write_text(sample_text.replace("/usr/local/bin/orch-store-proton-pass", "/nonexistent/orch-store"))
    assert main(["apply", str(f), "--plan"]) == 0  # the plan never calls the store program
