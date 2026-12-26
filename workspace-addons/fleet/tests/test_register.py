"""orch fleet apply part 2 with fake relay and publish admin APIs: registered and connected, a stopped run recovers,
a second run makes no admin write, tokens only on stdin, a workspace someone else made is left alone."""

import json
from pathlib import Path

import pytest
from test_apply import FakeServer, _ff

from orch_fleet import apply, register, serversetup, store
from orch_fleet.fleetfile import Refused

PRIV = "100.64.0.7"


class FakeAdmins(FakeServer):
    def __init__(self, root: Path):
        super().__init__(root)
        self.ws = {"relay": [], "publish": []}
        self.groups: list[dict] = []
        self.calls: list[tuple] = []
        self.n = 0
        self.stop_connect_for: str | None = None
        self.refresh_fails: set[str] = set()
        for role in ("relay", "publish"):
            f = self.p(f"/etc/orch-{role}/admin-token")
            f.parent.mkdir(parents=True)
            f.write_text(f"{role}-admin-token-0123456789\n")

    def _token(self, role):
        self.n += 1
        return f"{'orn' if role == 'relay' else 'orp'}_tok{self.n}"

    def http_json(self, method, url, headers, body=None):
        role = "relay" if ":8412/" in url else "publish"
        assert url.startswith(f"http://{PRIV}:") and list(headers.values()) == [
            f"{role}-admin-token-0123456789"
        ]
        path = url.split("/admin/api")[1]
        self.calls.append((role, method, path, body))
        ws = self.ws[role]
        if path == "/groups":
            if method == "GET":
                return 200, {"items": self.groups}
            g = {"id": f"grp_{len(self.groups)}", "name": body["name"]}
            self.groups.append(g)
            return 201, g
        if path == "/workspaces" and method == "GET":
            return 200, {"items": ws, "next": None}
        if path == "/workspaces":
            item = {"id": f"ws_{role[0]}{len(ws)}", "name": body["name"], "tags": body["tags"],
                    "group": body.get("group"), "rights": body.get("rights"), "token": self._token(role)}  # fmt: skip
            ws.append(item)
            return 201, {"id": item["id"], "token": item["token"]}
        wid = path.split("/")[2]
        item = next(x for x in ws if x["id"] == wid)
        if path.endswith("/token"):
            item["token"] = self._token(role)
            return 200, {"token": item["token"]}
        item.update(body)
        return 200, None

    def _as_user(self, u, cmd, cwd, stdin):
        args = cmd[1:] if cmd[0].endswith("orch") else None
        folder = self.p(cwd)
        if args and args[:2] == ["relay", "connect"]:
            wid = args[args.index("--workspace") + 1]
            assert stdin.strip() == next(x for x in self.ws["relay"] if x["id"] == wid)["token"]
            if u == self.stop_connect_for:
                return "", 1
            (folder / ".orch/secrets").mkdir(parents=True, exist_ok=True)
            (folder / ".orch/secrets/relay.json").write_text(json.dumps({"workspace": wid}))
            return "", 0
        if args and args[:2] == ["publish", "connect"]:
            assert args == ["publish", "connect", "--paste"]
            words = stdin.split()
            wid, tok = words[words.index("--workspace") + 1], words[words.index("--token") + 1]
            assert tok == next(x for x in self.ws["publish"] if x["id"] == wid)["token"]
            (folder / ".orch/secrets").mkdir(parents=True, exist_ok=True)
            (folder / ".orch/secrets/publish.json").write_text(json.dumps({"workspace": wid}))
            return "", 0
        if args and args[:3] == ["dashboard", "remote", "on"]:
            port, name = args[args.index("--port") + 1], args[args.index("--name") + 1]
            (folder / ".orch/config.toml").write_text(
                f'[dashboard]\nlisten = "{PRIV}"\nlisten_port = {port}\nlisten_name = "{name}"\n'
            )
            return "", 0
        if args and args[:2] == ["relay", "refresh"]:
            return "", (1 if u in self.refresh_fails else 0)
        if args and args[:2] == ["dashboard", "stop"]:  # the background dashboard orch addon add started
            return "", 0
        if cmd[0] == "tee":
            f = self.p(cmd[1])
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(stdin)
            return stdin, 0
        if cmd[0] == "systemctl":
            return ("active" if "is-active" in cmd else ""), 0
        return super()._as_user(u, cmd, cwd, stdin)


@pytest.fixture
def srv(tmp_path):
    return FakeAdmins(tmp_path / "root")


@pytest.fixture
def st(tmp_path):
    s = store.FileStore(tmp_path / "store")
    s.put("model-key-kunde-a", "sk-test-a")
    s.put("model-key-kunde-b", "sk-test-b")
    return s


def _run(srv, st, state_dir, ff=None):
    steps = serversetup.Steps(None, out=None)
    failed = apply.workspaces(ff or _ff(), srv, st, serversetup.Paths(srv.root), steps, state_dir,
                              Path("/opt/orch/bin/orch"), private_ip=PRIV)  # fmt: skip
    return failed, steps.lines


def _writes(srv):
    return [c for c in srv.calls if c[1] != "GET"]


def test_both_registered_and_connected_then_no_admin_write(srv, st, state_dir):
    failed, lines = _run(srv, st, state_dir)
    assert failed == []
    assert [g["name"] for g in srv.groups] == ["kunde-x"]
    assert {x["name"] for x in srv.ws["relay"]} == {"kunde-a", "kunde-b"}
    assert all(x["tags"] == ["fleet-kunde-x"] and x["group"] == "grp_0" for x in srv.ws["relay"])
    rights = {x["name"]: x["rights"] for x in srv.ws["publish"]}
    assert rights["kunde-b"] == {"files": True, "apps": False, "permanent": False, "public": False}
    for u in ("kunde-a", "kunde-b"):
        sec = srv.p(f"/home/{u}/workspace/.orch/secrets/relay.json")
        assert json.loads(sec.read_text())["workspace"].startswith("ws_r")
    assert not any("orn_" in " ".join(a) or "orp_" in " ".join(a) for a in srv.ran)  # tokens never on argv
    assert "orn_" not in json.dumps(lines) and "orp_" not in json.dumps(lines)
    unit = srv.p(f"/home/kunde-a/.config/systemd/user/{register.DASH_UNIT}").read_text()
    assert (
        "ExecStart=/opt/orch/bin/orch dashboard serve --port 8421\n" in unit
        and "WorkingDirectory=/home/kunde-a/workspace" in unit
    )
    # a background dashboard started earlier (no private listener) is stopped first; the service comes back
    assert "ExecStartPre" not in unit and "Restart=on-failure" in unit
    unit_b = srv.p(f"/home/kunde-b/.config/systemd/user/{register.DASH_UNIT}").read_text()
    assert "dashboard serve --port 8422\n" in unit_b  # each its own local port, never the shared default
    ran = [" ".join(a) for a in srv.ran]
    for u in ("kunde-a", "kunde-b"):  # each user's background dashboard stopped before its service starts
        mine = [a for a in ran if f" {u} " in a]
        stop = next(i for i, a in enumerate(mine) if a.endswith("orch dashboard stop"))
        assert stop < next(i for i, a in enumerate(mine) if "restart orch-dashboard.service" in a)
    assert next(x for x in lines if x["step"] == "admin writes")["outcome"] == "changed"

    srv.calls.clear()
    srv.ran.clear()
    failed, again = _run(srv, st, state_dir)
    assert failed == [] and _writes(srv) == []
    assert [x["step"] for x in again if x["outcome"] == "changed"] == []
    assert next(x for x in again if x["step"] == "admin writes")["line"] == "0 on relay and publish"
    assert not any(a[-2:] == ["dashboard", "stop"] or "restart" in a for a in srv.ran)  # nothing to restart


def test_a_run_stopped_after_create_recovers(srv, st, state_dir):
    srv.stop_connect_for = "kunde-a"
    failed, _ = _run(srv, st, state_dir)
    assert failed == ["kunde-a"]
    made = next(x for x in srv.ws["relay"] if x["name"] == "kunde-a")
    srv.stop_connect_for = None
    srv.calls.clear()
    failed, lines = _run(srv, st, state_dir)
    assert failed == []
    assert ("relay", "POST", f"/workspaces/{made['id']}/token", None) in srv.calls
    assert sum(1 for c in srv.calls if c[:3] == ("relay", "POST", "/workspaces")) == 0  # not made twice
    assert "connected" in next(x["line"] for x in lines if x["step"] == "kunde-a: relay")


def _refreshed(srv):
    return [a[2] for a in srv.ran if a[-2:] == ["relay", "refresh"]]


def test_relay_lists_refreshed_after_a_change_only(srv, st, state_dir):
    """A workspace connected before its group's others keeps an old list until it refreshes (harness VM)."""
    _, lines = _run(srv, st, state_dir)
    assert sorted(_refreshed(srv)) == ["kunde-a", "kunde-b"]
    assert next(x for x in lines if x["step"] == "relay lists")["outcome"] == "changed"
    srv.ran.clear()
    _, again = _run(srv, st, state_dir)
    assert _refreshed(srv) == [] and not any(x["step"] == "relay lists" for x in again)


def test_a_refresh_that_raises_does_not_stop_the_others(srv, st, state_dir, monkeypatch):
    real = srv._as_user

    def boom(u, cmd, cwd, stdin):
        if u == "kunde-a" and cmd[-2:] == ["relay", "refresh"]:
            raise OSError("user bus refused")
        return real(u, cmd, cwd, stdin)

    monkeypatch.setattr(srv, "_as_user", boom)
    failed, lines = _run(srv, st, state_dir)
    assert failed == [] and "kunde-b" in _refreshed(srv)
    step = next(x for x in lines if x["step"] == "relay lists")
    assert step["outcome"] == "failed" and "kunde-a" in step["line"]
    assert any(x["step"] == "admin writes" for x in lines)


def test_a_run_that_dies_before_the_refresh_still_refreshes_next_time(srv, st, state_dir, monkeypatch):
    monkeypatch.setattr(
        register, "refresh_lists", lambda done, steps: (_ for _ in ()).throw(KeyboardInterrupt)
    )
    with pytest.raises(KeyboardInterrupt):
        _run(srv, st, state_dir)
    monkeypatch.undo()
    srv.ran.clear()
    _run(srv, st, state_dir)
    assert sorted(_refreshed(srv)) == ["kunde-a", "kunde-b"]


def test_a_failed_refresh_is_tried_again_next_run(srv, st, state_dir):
    srv.refresh_fails = {"kunde-b"}
    _, lines = _run(srv, st, state_dir)
    step = next(x for x in lines if x["step"] == "relay lists")
    assert step["outcome"] == "failed" and "kunde-b" in step["line"]
    srv.refresh_fails = set()
    srv.ran.clear()
    _run(srv, st, state_dir)
    assert sorted(_refreshed(srv)) == ["kunde-a", "kunde-b"]
    srv.ran.clear()
    _run(srv, st, state_dir)
    assert _refreshed(srv) == []


def test_changed_rights_are_one_patch_with_the_whole_set(srv, st, state_dir):
    _run(srv, st, state_dir)
    srv.calls.clear()
    ff = _ff()
    ff.data["workspaces"][1]["publish"] = {"files": True, "apps": True}
    _run(srv, st, state_dir, ff)
    wid = next(x["id"] for x in srv.ws["publish"] if x["name"] == "kunde-b")
    rights = {"files": True, "apps": True, "permanent": False, "public": False}
    assert _writes(srv) == [("publish", "PATCH", f"/workspaces/{wid}", {"rights": rights})]


def test_a_workspace_someone_else_made_is_left_alone(srv, st, state_dir):
    srv.ws["relay"].append({"id": "ws_x", "name": "kunde-a", "tags": [], "group": None})
    failed, lines = _run(srv, st, state_dir)
    assert "kunde-a" in failed
    assert "did not make" in next(x["line"] for x in lines if x["outcome"] == "failed")
    assert not any(c[2].startswith("/workspaces/ws_x") for c in srv.calls)


def test_no_relay_admin_token_is_refused(srv, st, state_dir):
    srv.p("/etc/orch-relay/admin-token").unlink()
    with pytest.raises(Exception, match="run orch fleet server setup first"):
        _run(srv, st, state_dir)


def test_an_admin_token_behind_a_link_is_never_read(srv, st, state_dir, tmp_path):
    f = srv.p("/etc/orch-relay/admin-token")
    (tmp_path / "other").write_text("root-only")
    f.unlink()
    f.symlink_to(tmp_path / "other")
    with pytest.raises(Refused, match="is a link"):
        _run(srv, st, state_dir)
    assert srv.calls == []
