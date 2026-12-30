"""orch fleet apply part 1 with a fake server: two workspaces made, a second run changes nothing, one budget change
is one change, a failing workspace does not stop the other."""

import json
import subprocess
from pathlib import Path

import pytest

from orch_fleet import apply, fleetfile, pinned, serversetup, store
from orch_fleet.fleetfile import Refused

SAMPLE = Path(fleetfile.__file__).parent / "samples" / "fleet.yaml"


def _ff(text=None):
    return fleetfile.parse(text or SAMPLE.read_text(), SAMPLE, lambda t: None)


class FakeServer:
    def __init__(self, root: Path):
        self.root = root
        self.users: set[str] = set()
        self.ran: list[list[str]] = []
        self.user_managers_down: dict[str, str] = {}
        self.stdin: list[str | None] = []
        self.accounts: dict[str, list[dict]] = {}  # user -> usage accounts
        self.only_keys: dict[str, bool] = {}
        self.fail_init_for: str | None = None
        self.info: dict[str, tuple] = {}
        self.nft: str | None = None  # the port protection the kernel holds

    def p(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def which(self, name):
        return True

    def read(self, p):
        return Path(p).read_text() if Path(p).exists() else None

    def user_exists(self, u):
        return u in self.users

    def user_info(self, u):
        return self.info[u]

    def uid_of(self, u):
        return 1000 + sorted(self.users).index(u)

    def run(self, argv, check=True, env=None, cwd=None, stdin=None):
        self.ran.append(list(argv))
        self.stdin.append(stdin)
        out, rc = "", 0
        if argv[0] == "useradd":
            u = argv[-1]
            self.users.add(u)
            home = self.p(f"/home/{u}")
            home.mkdir(parents=True)
            home.chmod(0o755)
        elif argv[:2] == ["nft", "-f"]:
            self.nft = Path(argv[2]).read_text()
        elif argv[0] == "nft":
            out, rc = self.nft or "", 0 if self.nft else 1
        elif argv[:2] == ["systemctl", "is-active"] and argv[2].startswith("user@"):
            out = self.user_managers_down.get(argv[2], "active")
        elif argv[:2] == ["systemctl", "start"] and argv[2].startswith("user@"):
            self.user_managers_down.pop(argv[2], None)
        elif argv[:2] == ["loginctl", "enable-linger"]:
            f = self.p(f"/var/lib/systemd/linger/{argv[2]}")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.touch()
        elif argv[0] == pinned.RUNUSER:
            # root starts in "/" and the user's side changes folder (ORCH-5003)
            assert argv[3:8] == ["--", "/bin/sh", "-c", pinned.USER_CD, "sh"] and str(cwd) == "/", argv
            u, folder, cmd = argv[2], argv[8], argv[9:]
            assert env["HOME"] == f"/home/{u}" and "SUDO_USER" not in env
            out, rc = self._as_user(u, cmd, folder, stdin)
        if check and rc:
            raise Refused(f"{' '.join(argv[4:7])} failed (exit {rc})")
        return subprocess.CompletedProcess(argv, rc, out, "")

    def _as_user(self, u, cmd, cwd, stdin):
        if cmd[:2] == ["sh", "-c"] and "head -c" in cmd[2]:  # read a file as the user
            f = self.p(cmd[4])
            return (f.read_text(), 0) if f.exists() else ("", 3)
        if cmd[:2] == ["mkdir", "-p"]:
            self.p(cmd[2]).mkdir(parents=True, exist_ok=True)
            return "", 0
        args = cmd[1:]
        if args[0] == "init":
            if u == self.fail_init_for:
                return "", 1
            (self.p(cwd) / ".orch").mkdir(exist_ok=True)
            (self.p(cwd) / ".orch/addons.json").write_text(json.dumps({"active": {}}))
            (self.p(cwd) / ".orch/config.toml").write_text("")
            return "", 0
        if args[:2] == ["addon", "add"]:
            f = self.p(cwd) / ".orch/addons.json"
            d = json.loads(f.read_text())
            d["active"][args[2]] = {}
            f.write_text(json.dumps(d))
            return "", 0
        acc = self.accounts.setdefault(u, [])
        if args[:2] == ["usage", "list"]:
            return json.dumps({"accounts": acc}), 0
        if args[:2] == ["usage", "only-keys"]:
            if len(args) > 2 and args[2] == "on":
                self.only_keys[u] = True
            return json.dumps({"only_keys": self.only_keys.get(u, False)}), 0
        if args[:2] == ["usage", "add"]:
            limits = []
            if "--limit" in args:
                limits = [{"value": int(args[args.index("--limit") + 1][1:]), "unit": "$",
                           "period": args[args.index("--period") + 1]}]  # fmt: skip
            acc.append(
                {"id": f"a{len(acc)}", "label": args[2], "rule": {"limits": limits}, "key": stdin.strip()}
            )
            return "", 0
        a = next(x for x in acc if x["id"] == args[2])
        if args[:2] == ["usage", "key"]:
            a["key"] = stdin.strip()
        elif args[:2] == ["usage", "limit"]:
            a["rule"]["limits"][0]["value"] = int(args[3][1:])
        elif args[:2] == ["usage", "period"]:
            a["rule"]["limits"][0]["period"] = args[3]
        return "", 0


@pytest.fixture
def srv(tmp_path):
    return FakeServer(tmp_path / "root")


@pytest.fixture
def st(tmp_path):
    s = store.FileStore(tmp_path / "store")
    s.put("model-key-kunde-a", "sk-test-a")
    s.put("model-key-kunde-b", "sk-test-b")
    return s


def _part1(ff):
    """Part 1 alone: a workspaces-only server without dashboards (relay, publish and dashboards: test_register)."""
    ff.server["roles"] = ["workspaces"]
    for w in ff.data.get("workspaces", []):
        w.pop("dashboard", None)
    return ff


def _run(ff, srv, st, state_dir):
    _part1(ff)
    steps = serversetup.Steps(None, out=None)
    failed = apply.workspaces(
        ff, srv, st, serversetup.Paths(srv.root), steps, state_dir, Path("/opt/orch/bin/orch")
    )
    return failed, steps.lines


def test_two_workspaces_then_nothing_to_change(srv, st, state_dir):
    failed, lines = _run(_ff(), srv, st, state_dir)
    assert failed == []
    assert srv.users == {"kunde-a", "kunde-b"}
    assert (srv.p("/home/kunde-a").stat().st_mode & 0o777) == 0o700
    assert srv.p("/var/lib/systemd/linger/kunde-b").exists()
    acc = srv.accounts["kunde-a"][0]
    assert acc["label"] == "fleet:kunde-x" and acc["key"] == "sk-test-a"
    assert acc["rule"]["limits"] == [{"value": 100, "unit": "$", "period": "month"}]
    assert srv.only_keys == {"kunde-a": True, "kunde-b": True}
    added = json.loads((srv.p("/home/kunde-b/workspace") / ".orch/addons.json").read_text())["active"]
    assert set(added) == {"dashboard", "usage", "relay", "publish"}  # relay: true and publish turn theirs on
    assert not any("sk-test" in " ".join(a) for a in srv.ran)  # the key only ever on stdin
    assert "sk-test" not in json.dumps(lines) and "sk-test" not in (state_dir / "state.json").read_text()

    srv.ran.clear()
    failed, again = _run(_ff(), srv, st, state_dir)
    assert failed == [] and [x["step"] for x in again if x["outcome"] == "changed"] == []
    assert not any(a[0] in ("useradd", "loginctl") for a in srv.ran)
    writes = [
        a
        for a in srv.ran
        if a[0] == pinned.RUNUSER
        and a[10:12] not in (["usage", "list"], ["usage", "only-keys"])
        and a[9:11] != ["sh", "-c"]
    ]  # reads (sh -c ... head) change nothing; a[9:] is the user's command (pinned.as_user)
    assert all(a[10:12] in (["usage", "only-keys"],) for a in writes) or writes == []


def test_a_user_manager_that_failed_to_start_is_started_again(srv, st, state_dir):
    """Busy harness VM: user@<uid> timed out once; with linger already on, every later run failed at the
    dashboard (user bus refused) until the manager was started again."""
    _run(_ff(), srv, st, state_dir)
    unit = f"user@{srv.uid_of('kunde-b')}.service"
    srv.user_managers_down = {unit: "activating"}  # still starting: left alone
    srv.ran.clear()
    _run(_ff(), srv, st, state_dir)
    assert ["systemctl", "start", unit] not in srv.ran
    srv.user_managers_down = {unit: "failed"}
    srv.ran.clear()
    failed, lines = _run(_ff(), srv, st, state_dir)
    assert failed == [] and ["systemctl", "start", unit] in srv.ran
    assert next(x for x in lines if x["step"] == "kunde-b: user kunde-b")["outcome"] == "changed"
    srv.ran.clear()
    _run(_ff(), srv, st, state_dir)
    assert not any(a[:2] == ["systemctl", "start"] for a in srv.ran)


def test_one_changed_budget_is_exactly_one_change(srv, st, state_dir):
    _run(_ff(), srv, st, state_dir)
    _, lines = _run(
        _ff(SAMPLE.read_text().replace("budget: { usd: 50 }", "budget: { usd: 75 }")), srv, st, state_dir
    )
    changed = [x for x in lines if x["outcome"] == "changed"]
    assert [x["step"] for x in changed] == ["kunde-b: model"] and "$75 a month" in changed[0]["line"]
    assert srv.accounts["kunde-b"][0]["rule"]["limits"][0]["value"] == 75


def test_a_new_key_in_the_store_is_given_to_the_workspace(srv, st, state_dir):
    _run(_ff(), srv, st, state_dir)
    st.put("model-key-kunde-a", "sk-test-a2", rotate=True)
    _, lines = _run(_ff(), srv, st, state_dir)
    assert [x["line"] for x in lines if x["outcome"] == "changed"] == ["new API key"]
    assert srv.accounts["kunde-a"][0]["key"] == "sk-test-a2"


def test_a_failing_workspace_does_not_stop_the_other(srv, st, state_dir):
    srv.fail_init_for = "kunde-a"
    failed, lines = _run(_ff(), srv, st, state_dir)
    assert failed == ["kunde-a"]
    assert any(x["step"] == "kunde-a" and x["outcome"] == "failed" for x in lines)
    assert srv.accounts["kunde-b"][0]["label"] == "fleet:kunde-x"


def test_missing_key_in_the_store_fails_that_workspace(srv, tmp_path, state_dir):
    s = store.FileStore(tmp_path / "store2")
    s.put("model-key-kunde-b", "sk-test-b")
    failed, lines = _run(_ff(), srv, s, state_dir)
    assert failed == ["kunde-a"]
    assert "has no model-key-kunde-a" in next(x["line"] for x in lines if x["outcome"] == "failed")


def test_another_install_on_this_server_is_refused(srv, st, state_dir):
    _run(_ff(), srv, st, state_dir)
    with pytest.raises(Refused, match="belongs to install 'kunde-x'"):
        _run(_ff(SAMPLE.read_text().replace("install: kunde-x", "install: kunde-y")), srv, st, state_dir)


@pytest.mark.parametrize(
    ("info", "why"),
    [
        ((1001, "/home/kunde-a", ["kunde-a", "sudo"]), "group sudo"),
        ((33, "/home/kunde-a", []), "user id 33"),
        ((1001, "/var/www", []), "home /var/www"),
    ],
)
def test_an_existing_admin_user_is_refused(srv, st, state_dir, info, why):
    srv.users.add("kunde-a")
    srv.info["kunde-a"] = info
    failed, lines = _run(_ff(), srv, st, state_dir)
    assert "kunde-a" in failed and why in next(x["line"] for x in lines if x["outcome"] == "failed")
    assert "kunde-a" not in srv.accounts


def test_an_existing_plain_user_is_used(srv, st, state_dir):
    srv.users.add("kunde-a")
    srv.p("/home/kunde-a").mkdir(parents=True)
    srv.info["kunde-a"] = (1001, "/home/kunde-a", ["kunde-a"])
    failed, _ = _run(_ff(), srv, st, state_dir)
    assert failed == []


def test_no_private_address_refuses_before_any_change(srv, st, state_dir):
    steps = serversetup.Steps(None, out=None)
    with pytest.raises(Refused, match="private network address is not there"):
        apply.workspaces(
            _ff(), srv, st, serversetup.Paths(srv.root), steps, state_dir, Path("/opt/orch/bin/orch")
        )
    assert not [a for a in srv.ran if a[:1] == ["useradd"]]


def test_another_install_gets_no_admin_writes(srv, st, state_dir, monkeypatch):
    from orch_fleet import register, runstate

    runstate.write_state({"install": "other", "objects": {}}, state_dir)
    monkeypatch.setattr(register, "Admin", lambda *a: pytest.fail("an admin client was made"))
    steps = serversetup.Steps(None, out=None)
    with pytest.raises(Refused, match="belongs to install 'other'"):
        apply.workspaces(_ff(), srv, st, serversetup.Paths(srv.root), steps, state_dir, Path("/opt/orch/bin/orch"),
                         private_ip="100.64.0.7")  # fmt: skip


def test_a_failed_list_never_reads_as_empty():
    class Sys:
        def run(self, argv, **k):
            return subprocess.CompletedProcess(
                argv, 1, json.dumps({"error": "usage add-on not reachable"}), ""
            )

        def uid_of(self, u):
            return 1001

    me = apply.AsUser(Sys(), "kunde-a", "/home/kunde-a", Path("/opt/orch/bin/orch"))
    with pytest.raises(Refused, match="usage list failed for kunde-a: usage add-on not reachable"):
        me.orch_json("/home/kunde-a/workspace", "usage", "list")


def test_user_files_are_read_as_the_user_never_by_root(srv, st, state_dir, monkeypatch):
    opened = []
    real = Path.read_text

    def spy(self, *a, **k):
        if "/home/" in str(self) and "/.orch/" in str(self):
            opened.append(str(self))
        return real(self, *a, **k)

    _run(_ff(), srv, st, state_dir)  # make the workspaces first
    monkeypatch.setattr(Path, "read_text", spy)
    srv.ran.clear()
    _run(_ff(), srv, st, state_dir)
    reads = [a for a in srv.ran if a[0] == pinned.RUNUSER and a[9:11] == ["sh", "-c"]]
    assert any(a[-1].endswith("/.orch/addons.json") for a in reads)
    assert [o for o in opened if "fake" not in o and not o.endswith("addons.json")] == []


def test_apply_brings_the_shared_orch_to_the_files_addons(monkeypatch):
    """apply alone, with a file that lists a new add-on: the shared orch gets it before any workspace step
    (a workspace user cannot install into it; Debian 13 harness VM, ORCH-4482)."""
    ff = _ff()
    got, lines = [], []
    monkeypatch.setattr(
        pinned, "orch_tool", lambda commit, addons, sysm, base: got.append((commit, addons)) or "ok"
    )
    apply.shared_orch(
        ff, object(), lambda step, outcome, line="": lines.append((step, outcome, line)) or outcome
    )
    commit = ff.data["releases"]["orch"]["commit"]
    assert got == [(commit, serversetup.tool_addons(ff))]
    assert {"fleet", "usage", "dashboard", "relay", "publish"} <= set(got[0][1])
    assert lines == [("orch", "ok", commit[:12])]


def test_workspace_addons_adds_relay_and_publish_only_when_connected():
    """A workspace with relay: true or a publish block gets those add-ons, else connecting is refused
    ("The relay add-on is not turned on in this workspace", Debian 13 harness VM, ORCH-4483)."""
    w = {"addons": ["dashboard"], "relay": True, "publish": {"files": True}}
    assert fleetfile.workspace_addons(w) == ["dashboard", "relay", "publish"]
    assert fleetfile.workspace_addons({"addons": ["relay"], "relay": True, "publish": False}) == ["relay"]
    assert fleetfile.workspace_addons({"relay": False}) == []


@pytest.mark.parametrize("group", ["disk", "shadow", "orch-relay"])
def test_an_existing_user_in_a_powerful_group_is_not_plain(srv, st, state_dir, group):
    srv.users.add("kunde-a")
    srv.info["kunde-a"] = (1000, "/home/kunde-a", ["kunde-a", group])
    failed, lines = _run(_ff(), srv, st, state_dir)
    assert failed == ["kunde-a"] and any(f"in group {group}" in x["line"] for x in lines)


def test_root_never_changes_into_a_workspace_users_folder(tmp_path):
    """ORCH-5003: the folder is the user's; a link in its place would take root into another user's closed home
    and leave the user's program there. Root starts in "/" and the user's side does the cd."""
    seen = []

    class Sys:
        def uid_of(self, u):
            return 1001

        def run(self, argv, *, cwd=None, env=None, check=True, stdin=None):
            seen.append((list(argv), str(cwd)))
            return subprocess.CompletedProcess(argv, 0, "", "")

    au = apply.AsUser(Sys(), "kunde-a", "/home/kunde-a")
    au.run(["true"])
    au.orch_cmd("/home/kunde-a/workspace", "addon", "list")
    au.read("/home/kunde-a/workspace/.orch/addons.json")
    assert [cwd for _, cwd in seen] == ["/", "/", "/"]
    for argv, _ in seen:
        assert argv[:8] == [pinned.RUNUSER, "-u", "kunde-a", "--", "/bin/sh", "-c", pinned.USER_CD, "sh"]
    assert [argv[8] for argv, _ in seen] == ["/home/kunde-a", "/home/kunde-a/workspace", "/home/kunde-a"]


def test_the_users_side_changes_folder_and_a_folder_it_cannot_enter_is_said(tmp_path):
    inside = tmp_path / "ws"
    inside.mkdir()
    cd = ["/bin/sh", "-c", pinned.USER_CD, "sh"]
    r = subprocess.run([*cd, str(inside), "pwd", "-P"], cwd="/", capture_output=True, text=True, check=False)
    assert r.returncode == 0 and Path(r.stdout.strip()) == inside.resolve()
    r = subprocess.run(
        [*cd, str(tmp_path / "gone"), "pwd"], cwd="/", capture_output=True, text=True, check=False
    )
    assert r.returncode == pinned.NO_FOLDER and r.stdout == ""

    class Sys:
        def uid_of(self, u):
            return 1001

        def run(self, argv, *, cwd=None, env=None, check=True, stdin=None):
            return subprocess.run(argv[4:], cwd="/", capture_output=True, text=True, check=False)

    with pytest.raises(Refused, match="kunde-a cannot open the folder .*gone"):
        apply.AsUser(Sys(), "kunde-a", str(tmp_path)).orch_cmd(
            str(tmp_path / "gone"), "addon", "list", check=False
        )
    with pytest.raises(Refused, match=r"false failed for kunde-a \(exit 1\)"):
        apply.AsUser(Sys(), "kunde-a", str(tmp_path)).run(["false"])
