"""The command store with a fake store program that follows the recipe rules, the bootstrap file, and setup
storing the relay and publish keys through it with nothing secret in any output."""

# ruff: noqa: F811 - the server fixture comes from test_serversetup by import

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from test_serversetup import _ff, _setup, server  # noqa: F401 - the fake server fixture

from orch_fleet import store
from orch_fleet.serversetup import key_bytes
from orch_fleet.store import Bootstrap, CommandStore, StoreError

RECIPES = Path(store.__file__).parent / "recipes"
FAKE = """#!/bin/sh
# a store program by the recipe rules: get prints or exits 3, put reads stdin; it needs FAKE_LOGIN to be set
[ "${FAKE_LOGIN:-}" = "letmein-0123456789" ] || { echo "not signed in" >&2; exit 1; }
d="$FAKE_DIR"; f="$d/$(printf '%s' "$2" | tr '/' '_')"
case "$1" in
get) [ -f "$f" ] || exit 3; cat "$f" ;;
put) cat > "$f" ;;
esac
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    prog = tmp_path / "orch-store-fake"
    prog.write_text(FAKE)
    prog.chmod(0o755)
    (tmp_path / "vault").mkdir()
    monkeypatch.setenv("FAKE_DIR", str(tmp_path / "vault"))
    return prog


def _boot(tmp_path, mode=0o600, text="FAKE_LOGIN=letmein-0123456789\n"):
    b = tmp_path / "bootstrap.env"
    b.write_text(text)
    b.chmod(mode)
    return b


def test_recipe_rules_missing_is_none_and_a_failure_stops(fake, tmp_path):
    st = CommandStore([str(fake), "get", "{name}"], [str(fake), "put", "{name}"], _boot(tmp_path))
    assert st.get("kunde-x/relay/admin-token") is None
    assert st.put("kunde-x/relay/admin-token", "tok-1") == "changed"
    assert st.get("kunde-x/relay/admin-token") == "tok-1"
    locked = CommandStore([str(fake), "get", "{name}"], [str(fake), "put", "{name}"])  # not signed in
    with pytest.raises(StoreError, match="could not read .* Check its sign-in"):
        locked.get("kunde-x/relay/admin-token")


def test_bootstrap_must_be_root_only(fake, tmp_path):
    st = CommandStore([str(fake), "get", "{name}"], [str(fake), "put", "{name}"], _boot(tmp_path, 0o644))
    with pytest.raises(StoreError, match="only root can read"):
        st.get("x")


def test_bootstrap_forget_deletes_the_file_and_cloud_init_copies(tmp_path):
    b = Bootstrap(_boot(tmp_path))
    copy = tmp_path / "user-data.txt"
    copy.write_text(f"write_files:\n  - path: {b.path}\n    encoding: b64\n    content: RkFLRV9MT0dJTj0=\n")
    other = tmp_path / "user-data.txt.i"
    other.write_text("nothing of it here")
    gone = b.forget((str(copy), str(other)))
    assert gone == [str(b.path), str(copy)] and other.exists() and not b.path.exists()
    assert Bootstrap(b.path).values() == {}  # a later run: the program signs in by itself


def test_setup_stores_server_keys_through_a_recipe_with_nothing_secret_shown(
    fake,
    tmp_path,
    server,
    state_dir,
    capsys,
):
    secretscan = pytest.importorskip("orch.secretscan")
    st = CommandStore([str(fake), "get", "{name}"], [str(fake), "put", "{name}"], _boot(tmp_path))
    lines = _setup(_ff(tmp_path), server, st, state_dir)
    assert st.get("kunde-x/relay/master.key") == "new-relay-master.key"
    app_key = st.get("kunde-x/publish/app-env.key")  # made by setup itself, raw bytes
    assert len(key_bytes(app_key)) == 32
    shown = json.dumps(lines) + capsys.readouterr().out + json.dumps([a for a in server.ran])
    for v in ("new-relay-master.key", "new-publish-admin-token", app_key, "letmein-0123456789"):
        assert v not in shown
    assert not secretscan.find(shown)


def test_recipes_are_plain_sh_and_runnable():
    names = sorted(p.name for p in RECIPES.glob("*.sh"))
    assert names == ["bitwarden.sh", "gopass.sh", "openbao.sh", "proton-pass.sh"]
    for p in RECIPES.glob("*.sh"):
        assert p.read_text().startswith("#!/bin/sh\n")
        assert os.stat(p).st_mode & stat.S_IXUSR
        r = subprocess.run(["sh", "-n", str(p)], capture_output=True, text=True, check=False)
        assert r.returncode == 0, r.stderr


def test_proton_pass_recipe_never_reads_a_failure_as_missing(tmp_path):
    """pass-cli that cannot list (not signed in) makes get fail (1), not say missing (3)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fake = bin_ / "pass-cli"
    fake.write_text(
        '#!/bin/sh\n[ "$FAIL" = 1 ] && exit 1\necho \'{"items": [{"content": {"title": "have"}}]}\'\n'
    )
    fake.chmod(0o755)
    env = {"PATH": f"{bin_}:/usr/bin:/bin"}

    def get(name, fail):
        return subprocess.run(["sh", str(RECIPES / "proton-pass.sh"), "get", name], env={**env, "FAIL": fail},
                              capture_output=True, text=True, check=False).returncode  # fmt: skip

    assert get("missing", "0") == 3
    assert get("missing", "1") == 1


def test_bootstrap_stays_until_apply_has_read_the_model_keys(tmp_path):
    from orch_fleet import cli, serversetup

    b = _boot(tmp_path)
    st = CommandStore(["/bin/true", "{name}"], ["/bin/true", "{name}"], b)
    steps = serversetup.Steps(None, out=None)
    cli._after_run(st, steps, last=False)
    assert b.exists()
    st.bootstrap.forget = lambda copies=None: Bootstrap.forget(st.bootstrap, [])
    cli._after_run(st, steps)
    assert not b.exists()
