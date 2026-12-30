"""e2e driver. Started by run.sh inside `env -i` (clean environment). Usage: main.py <id|all> --mode local|live."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import lib  # noqa: E402
import parts  # noqa: E402
from lib import Admin, Fail, Resp, Skip, check, http  # noqa: E402

REGISTRY = lib.REGISTRY


class E:
    """Everything a scenario needs."""

    def __init__(self, mode: str, tmp: Path, repo: Path, run_id: str):
        self.mode, self.tmp, self.repo, self.run_id = mode, tmp, repo, run_id
        self.home = tmp / "home"
        self.bin = tmp / "bin"
        self.pids: list[int] = []
        self.used_ports: set[int] = set()
        self.pub: lib.Server | None = None
        self.rel: lib.Server | None = None
        self.creds: dict[tuple[str, str], tuple[str, str]] = {}
        self.cleanup: list = []
        self._inited: set[str] = set()
        self.places: dict[str, Path] = {}  # workspace name -> its folder, when it is not under ws_dir
        self._addons = False
        self._rules_done = False
        # workspace folders whose person let unsigned messages in (relay_all); kept by folder, not as one flag:
        # A23 runs relay_all on workspaces of its own and then puts the run's state back (nightly 47000600810)
        self._unsigned_let_in: set[str] = set()
        self.path = os.pathsep.join(
            [str(self.bin)] + [p for p in os.environ.get("E2E_PATH_EXTRA", "").split(os.pathsep) if p]
            + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
        )
        self.env = {
            "HOME": str(self.home), "PATH": self.path, "USER": "e2e", "LANG": os.environ.get("LANG", "en_US.UTF-8"),
            "TERM": "dumb", "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", ""),
            "UV_TOOL_DIR": str(tmp / "uvtools"), "UV_TOOL_BIN_DIR": str(self.bin),
            "ORCH_REPO": str(repo), "ORCH_HOME": os.environ.get("E2E_ORCH_HOME") or str(tmp / "orch-tool"),
            "ORCH_HOME_STRICT": "1",
            # as e2e/full and e2e/agents: a busy test machine never holds a helper start back (ORCH-2502's hold
            # left Fernscout's helper unstarted on the Mac that also builds the phone app, ORCH-2530)
            "ORCH_NO_LOAD_HOLD": "1",
            "GIT_AUTHOR_NAME": "e2e", "GIT_AUTHOR_EMAIL": "e2e@example.invalid",
            "GIT_COMMITTER_NAME": "e2e", "GIT_COMMITTER_EMAIL": "e2e@example.invalid",
            "GIT_CONFIG_GLOBAL": str(self.home / ".gitconfig"), "GIT_TERMINAL_PROMPT": "0",
        }
        self.env = {k: v for k, v in self.env.items() if v != ""}
        self.ws_dir = tmp / "ws"
        self.orch_home = Path(self.env["ORCH_HOME"])
        self.bins: dict = {}

    # -- running things --
    def sh(self, cmd, cwd=None, input=None, env=None, timeout=300, check_rc=False, stdin=None):
        if isinstance(input, str):
            input = input.encode()
        # no input: stdin is /dev/null, never the runner's own stdin (a pipe that stays open would make a command
        # that reads its input, such as a hook's `orch run event`, wait for it)
        io = {"input": input} if input is not None else {"stdin": stdin if stdin is not None else subprocess.DEVNULL}
        p = subprocess.run(cmd, cwd=cwd or self.tmp, env={**self.env, **(env or {})}, **io,
                           capture_output=True, timeout=timeout)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        if check_rc and p.returncode != 0:
            raise Fail(f"{' '.join(map(str, cmd))[:80]} exit {p.returncode}: {(err or out).strip()[-200:]}")
        return p.returncode, out, err

    def orch(self, ws, *args, ok=True, by=None):
        """Run orch in a workspace. Returns (rc, stdout, stderr); with ok=True a non-zero exit fails."""
        a = list(args)
        if by:
            a += ["--by", by]
        rc, out, err = self.sh(["orch", *a], cwd=self.path_of(ws))
        if ok and rc != 0:
            raise Fail(f"orch {' '.join(a)[:60]} exit {rc}: {(err or out).strip()[-200:]}")
        return rc, out, err

    def person(self, ws, *args, ok=True):
        """A person's action (answer, ticket done, relay connect ...), no --by, at a terminal: an unattended
        caller is a helper (ORCH-2108)."""
        rc, out, err = self.at_terminal(["orch", *args], cwd=self.path_of(ws))
        if ok and rc != 0:
            raise Fail(f"orch {' '.join(map(str, args))[:60]} (as the person) exit {rc}: {(err or out).strip()[-200:]}")
        return rc, out, err

    def at_terminal(self, cmd, cwd=None, env=None):
        """Run `cmd` with a terminal as its input: what orch takes only from a person at a terminal (accepting a
        workspace's key, allowing a delegate or start, ORCH-1202). Returns (rc, out, err)."""
        import os
        import pty

        master, slave = pty.openpty()
        try:
            return self.sh(cmd, cwd=cwd, env=env, stdin=slave)
        finally:
            os.close(slave)
            os.close(master)

    def person_at_terminal(self, ws, *args):
        """A person's action at a terminal in a workspace of this run (no --by)."""
        rc, out, err = self.at_terminal(["orch", *args], cwd=self.path_of(ws))
        if rc != 0:
            raise Fail(f"orch {' '.join(map(str, args))[:60]} (at a terminal) exit {rc}: {(err or out).strip()[-200:]}")
        return rc, out, err

    def accept_each_other(self, sides: dict) -> None:
        """Message keys (ORCH-1202): a workspace holds what a sender sends until a person accepted the
        sender's key once. `sides` maps a relay workspace id to (cwd, env) of its folder. Each accepts every
        other one the relay lists for it (a rule between them), by the fingerprint the other shows itself (as
        on its Settings page), at a terminal like the person."""
        def run(side, *args, tty=False):
            cwd, env = sides[side]
            cmd = ["orch", *args]
            rc, out, err = self.at_terminal(cmd, cwd=cwd, env=env) if tty else self.sh(cmd, cwd=cwd, env=env)
            if rc != 0:
                raise Fail(f"orch {' '.join(map(str, args))[:60]} exit {rc}: {(err or out).strip()[-200:]}")
            return out

        if len(sides) < 2:
            return
        own = {}
        for w in sides:
            run(w, "relay", "refresh")
            own[w] = json.loads(run(w, "relay", "status", "--json")).get("fingerprint")
        for w in sides:
            for c in json.loads(run(w, "relay", "contacts", "list", "--json")).get("items", []):
                peer = c.get("id")
                if peer not in sides or c.get("state") == "accepted" or not c.get("fingerprint") or not own[peer]:
                    continue
                run(w, "relay", "contacts", "accept", peer, "--fingerprint", own[peer], tty=True)

    def orchj(self, ws, *args, by=None):
        rc, out, err = self.orch(ws, *args, "--json", by=by)
        try:
            return json.loads(out)
        except ValueError:
            raise Fail(f"orch {' '.join(args)[:50]} did not print JSON: {out[:150]}") from None

    def path_of(self, ws) -> Path:
        return ws if isinstance(ws, Path) else self.ws(ws)

    # -- workspaces --
    def ws(self, name: str) -> Path:
        """Pilatus (git), Home (no git), Reports (git + local bare remote). Created and `orch init`-ed once."""
        d = self.places.get(name) or self.ws_dir / name  # a scenario's own folder (the W2W demo workspaces)
        if name not in self._inited:
            d.mkdir(parents=True, exist_ok=True)
            if name in ("Pilatus", "Reports"):
                self.sh(["git", "init", "-q", "-b", "main"], cwd=d, check_rc=True)
            if name == "Reports":
                rem = self.tmp / "reports-remote.git"
                self.sh(["git", "init", "-q", "--bare", "-b", "main", str(rem)], check_rc=True)
                self.sh(["git", "remote", "add", "origin", str(rem)], cwd=d, check_rc=True)
            self.sh(["orch", "init"], cwd=d, check_rc=True)
            self._inited.add(name)
        return d

    def addon_add(self, ws, name: str, *flags: str):
        """`orch addon add <name|folder> --yes` (the consent text is printed, not asked)."""
        return self.sh(["orch", "addon", "add", str(name), "--yes", *flags], cwd=self.path_of(ws), timeout=600)

    def sched_config(self, ws, agent_line: str, interval: int = 2, inbox_every: int | None = None):
        """Write the [automation] table of .orch/config.toml (agent_line is a TOML line `agent = ...`)."""
        p = self.path_of(ws) / ".orch" / "config.toml"
        extra = f"inbox_every = {inbox_every}\n" if inbox_every else ""
        cmd = agent_line.split("=", 1)[1].strip()  # the agent is core's [workspace] agent now (generic adapter)
        p.write_text(f'[workspace]\nagent = "e2eagent"\n\n[agents.e2eagent]\nadapter = "generic"\ncommand = {cmd}\n\n'
                     f"[automation]\ninterval = {interval}\n{extra}")
        # the machine's yes for this agent command (a person's click in real life; the harness plays the person)
        allow = ("import sys; from pathlib import Path; from orch import config; r = Path(sys.argv[1]); "
                 "[config.allow_agent(r, p['name'], p['key'], 'human:e2e') for p in config.pending_agents(r)]")
        rc, out, err = self.sh([lib.tool_python(self.bin), "-c", allow, str(self.path_of(ws))])
        if rc != 0:
            raise Fail(f"allow the e2e agent: {(err or out)[-200:]}")

    def ensure_addons(self):
        if not self._addons:
            for a in ("dashboard", "automation"):
                rc, out, err = self.addon_add(self.ws("Pilatus"), a)
                if rc != 0:
                    raise Fail(f"addon add {a}: {(err or out)[-200:]}")
            self._addons = True

    def label(self, name: str) -> str:
        return name if self.mode == "local" else f"e2e-{self.run_id}-{name}"

    def connect_publish(self, name: str, rights=None, tags=None, desc=None) -> tuple[str, str]:
        key = ("pub", name)
        if key not in self.creds:
            r = self.pub.admin.call("POST", "/admin/api/workspaces", {
                "name": self.label(name), "description": desc or f"{name} workspace", "tags": tags or [name.lower()],
                "rights": rights or {"files": True, "apps": True, "permanent": False, "public": False}})
            check(r.status == 201, f"publish admin add {name}: {r}")
            j = r.json()
            self.creds[key] = (j["id"], j["token"])
            self.prompts = getattr(self, "prompts", {})
            self.prompts[key] = j.get("prompt", "")
            self.cleanup.append(lambda i=j["id"]: self.pub.admin.call("DELETE", f"/admin/api/workspaces/{i}"))
            self.orch(self.ws(name), "addon", "add", "publish", "--yes")  # what the admin prompt runs first
            self.orch(self.ws(name), "publish", "connect", self.pub.url, "--workspace", j["id"], "--token", j["token"])
        return self.creds[key]

    def connect_relay(self, name: str, tags=None, desc=None) -> tuple[str, str]:
        key = ("rel", name)
        if key not in self.creds:
            r = self.rel.admin.call("POST", "/admin/api/workspaces", {
                "name": self.label(name), "description": desc or f"{name} workspace", "tags": tags or [name.lower()]})
            check(r.status == 201, f"relay admin add {name}: {r}")
            j = r.json()
            self.prompts = getattr(self, "prompts", {})
            self.prompts[key] = j.get("prompt", "")
            self.cleanup.append(lambda i=j["id"]: self.rel.admin.call("DELETE", f"/admin/api/workspaces/{i}"))
            self.orch(self.ws(name), "addon", "add", "relay", "--yes")
            # not cached before the connect worked: every scenario that needs a connected relay is an XFAIL (#799), not a fail
            self.person(self.ws(name), "relay", "connect", self.rel.url, "--workspace", j["id"], "--token", j["token"])
            self.creds[key] = (j["id"], j["token"])
            self.accept_relay_peers()
        return self.creds[key]

    def accept_relay_peers(self) -> None:
        """Every test workspace of this run on the relay accepts the others it can reach (after a connect and
        after rules change)."""
        self.accept_each_other({self.creds[k][0]: (self.ws(k[1]), None) for k in self.creds if k[0] == "rel"})

    def relay_all(self):
        """R1 setup: three relay workspaces and the rules Pilatus->Reports (all four), Home->Pilatus (text)."""
        ids = {n: self.connect_relay(n, tags={"Pilatus": ["engineering", "product"], "Home": ["private", "notes"],
                                              "Reports": ["reports", "weekly"]}[n],
                                     desc={"Pilatus": "Product work for Pilatus", "Home": "Private notes at home",
                                           "Reports": "Writes the weekly reports"}[n])[0]
               for n in ("Pilatus", "Home", "Reports")}
        if not self._rules_done:
            cur = self.rel.admin.call("GET", "/admin/api/rules").json() or {"rules": []}
            old = cur.get("rules", [])
            mine = [
                {"from": ids["Pilatus"], "to": ids["Reports"], "text": True, "files": True, "delegate": True, "start": True},
                {"from": ids["Home"], "to": ids["Pilatus"], "text": True, "files": False, "delegate": False, "start": False},
            ]
            r = self.rel.admin.call("PUT", "/admin/api/rules", {"rules": old + mine})
            check(r.status == 200, f"set rules: {r}")
            self.cleanup.append(lambda: self.rel.admin.call("PUT", "/admin/api/rules", {"rules": old}))
            self._rules_done = True
            self.accept_relay_peers()
        # These scenarios hand-post raw messages without an envelope (e.rapi), as an old peer would; the
        # default refuses those (ORCH-2764), so each receiver's person lets them in here. The default itself
        # runs in the w2w flows (MSG-*, real sends) and R19 (scenarios_msgsig.py).
        for n in ("Pilatus", "Home", "Reports"):
            where = str(self.ws(n))
            if where not in self._unsigned_let_in:
                self.person_at_terminal(n, "relay", "contacts", "unsigned", "allow")
                self._unsigned_let_in.add(where)
        return ids

    # -- relay as a workspace (raw api) --
    def rapi(self, name: str, method: str, path: str, body=None, headers=None) -> Resp:
        wid, tok = self.creds[("rel", name)]
        h = {"X-Orch-Workspace": wid, "Authorization": f"Bearer {tok}", **(headers or {})}
        return http(method, self.rel.url + path, h, body)

    def papi(self, name: str, method: str, path: str, body=None, headers=None) -> Resp:
        wid, tok = self.creds[("pub", name)]
        h = {"X-Orch-Workspace": wid, "Authorization": f"Bearer {tok}", **(headers or {})}
        return http(method, self.pub.url + path, h, body)

    def msg(self, frm: str, to: str, typ: str, body: dict, **kw) -> dict:
        import secrets
        m = {"schema": "orch.msg/1", "id": "m_" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(16)),
             "from": frm, "to": to, "type": typ, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
             "body": body}
        m.update(kw)
        return m


# Known product bugs: a scenario that fails with one of these texts is an expected failure (XFAIL), not a red nightly.
# Delete the line when the issue is fixed.
KNOWN = [
    ("has a password or secret value on line", "https://github.com/severinlindenmann/orch/issues/997"),  # random binary (P2)
    ("Skills updated; helpers use them from their next session", "https://github.com/severinlindenmann/orch/issues/923"),
    ("The file has a password or secret value, so nothing was sent", "https://github.com/severinlindenmann/orch/issues/997"),
]


# ORCH-2836 (cut-over part 1): these read the old phone views (/v1/phone/questions|items|updates|messages). Since the
# relay always fans out, a workspace sends once to `person` and a phone reads /v1/feed, so the old views get nothing
# new; the views and these scenarios go with part 2 of the cut-over (ported to the feed). MSG-D, MSG-E, MSG-H and
# MSG-I to MSG-K cover the same flows on the feed now. Delete a line when its scenario is ported.
OLD_PHONE_VIEW = {"R15", "F1", "M2", "M3", "V2-M1", "V3-P1", "V3-P2", "V3-P3", "V3-P8", "V3-P9", "V3-P10", "AG-F1", "AG-W5"}


def run_scenarios(e: E, ids: list[str], out_md: Path) -> dict:
    results = {}
    lines = []
    for sid in ids:
        sc = REGISTRY[sid]
        t0 = time.time()
        try:
            if sc["local_only"] and e.mode != "local":
                raise Skip("local mode only")
            if sid in OLD_PHONE_VIEW:
                raise Skip("reads the old phone views: to be ported to /v1/feed (ORCH-2836 part 2)")
            note = sc["fn"](e)
            status, reason = "PASS", note or ""
        except Skip as s:
            status, reason = "SKIP", str(s)
        except Fail as f:
            status, reason = "FAIL", str(f)
            for needle, issue in KNOWN:
                if needle in str(f):
                    status, reason = "XFAIL", f"known product bug {issue}: {str(f)[:140]}"
                    break
        except Exception as x:  # noqa: BLE001
            status, reason = "FAIL", f"{type(x).__name__}: {x} ({traceback.format_exc().splitlines()[-3].strip()})"
        try:  # no scenario leaves add-on servers behind (they would show in the next one's `orch status`, and as a LEAK)
            e.sh(["orch", "stop", "--all"], cwd=e.tmp, timeout=120)
        except Exception:  # noqa: BLE001
            pass
        reason = " ".join(str(reason).split())[:int(os.environ.get("E2E_REASON_MAX", "300"))]
        line = f"{sid:<5} {status:<4} {reason}"
        print(line, flush=True)
        lines.append(f"- {line}  ({time.time() - t0:.0f}s)")
        results[sid] = status
        with open(out_md, "a") as f:
            f.write(lines[-1] + "\n")
    return results


# The short set that runs on every pull request (e2e-smoke.yml, under 5 minutes): the core CLI and ticket flow, add-ons and
# the v2 workspace scenarios. No relay/publish server and no agent, so no cargo build; those have their own PR jobs.
SMOKE = ["W0", "W3", "W4", "W5", "W5T", "W8", "W9", "W10", "A0", "A4", "A7", "A8", "A9", "A10", "V2-C1", "V2-T1", "V2-E1"]
# smoke-offline: the same set without W0, the one that downloads develop's installer and uv from the internet (it
# checks GitHub's develop, not the code under test). The merge queue's local group check runs this (ORCH-1124): on
# 22 Nov W0 alone turned a green group red when GitHub dropped the connection.
SMOKE_OFFLINE = [s for s in SMOKE if s != "W0"]


def install(e: E) -> str:
    """This checkout's orch, installed for the run (into its own tool folder). Returns what went wrong, or ""."""
    r = subprocess.run(["uv", "tool", "install", str(e.repo / "workspace")], env=e.env, capture_output=True, text=True)
    if r.returncode:
        return r.stderr[-400:]
    # a dev install: add-on add / update may change this orch's own tool folder (a normal install refuses
    # another ORCH_HOME, MSG_ENV_CHANGE); the same record the installer writes with ORCH_INSTALL_KIND=dev
    subprocess.run([lib.tool_python(e.bin), "-c", "import sys; from pathlib import Path; "
                    "from orch import home as h; h.write_install_record(Path(sys.prefix), 'dev')"],
                   env=e.env, capture_output=True, text=True)
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("what")
    ap.add_argument("--mode", default="local", choices=["local", "live"])
    ap.add_argument("--fast", action="store_true", help="skip slow scenarios (A5)")
    ap.add_argument("--tmp", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--bins", default="")
    a = ap.parse_args()
    import scenarios_ws, scenarios_addons, scenarios_pub, scenarios_rel, scenarios_misc, scenarios_v2, scenarios_phone_v3, scenarios_sim, scenarios_look, scenarios_sync, scenarios_factory, scenarios_lessons, scenarios_services, scenarios_usage, scenarios_queue, scenarios_auto, scenarios_people, scenarios_msgsig, scenarios_w2w, scenarios_fanout, scenarios_hard, scenarios_marketplace, scenarios_marketplace_git, scenarios_own_addon, scenarios_mac, scenarios_story, scenarios_flows  # noqa: F401,E401

    ids = parts.select(a.what, REGISTRY, SMOKE, SMOKE_OFFLINE)
    for s in ids:
        if s not in REGISTRY:
            print(f"unknown scenario {s}; known: {', '.join(sorted(REGISTRY))}")
            return 2
    for h in parts.HARNESSES:
        if h in ids and len(ids) > 1:
            # a harness never ends by itself (it waits for ctl/stop) and V3-SIM sorts before every V3-P*: in a
            # list it would block the whole run (ORCH-1012, the V3 group hung for 20 minutes)
            print(f"{h} is a long-lived harness and runs alone: e2e/run.sh {h} (stop it with ctl/stop)")
            return 2
    if a.fast:
        ids = [s for s in ids if not REGISTRY[s]["slow"]]
    tmp, repo = Path(a.tmp), Path(a.repo)
    run_id = tmp.name.rsplit("-", 1)[-1].lower()
    e = E(a.mode, tmp, repo, run_id)
    e.bins = json.loads(a.bins) if a.bins else {}
    out_dir = repo / "e2e" / "out" / time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_md = out_dir / "results.md"
    out_md.write_text(f"# e2e {a.mode} {a.what} {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n")
    (e.home).mkdir(parents=True, exist_ok=True)
    (e.home / ".gitconfig").write_text("[init]\n\tdefaultBranch = main\n")
    try:
        print(f"e2e {a.mode}: {len(ids)} scenarios, tmp {tmp}", flush=True)
        problem = install(e)
        if problem:
            print("orch install failed:", problem)
            return 1
        if shutil.which("claude", path=e.path) is None:
            # orch links its skills into the folder of every agent it finds on the PATH (W1, A12, A13): a CI runner
            # has none, so a stand-in that only exists keeps those checks the same everywhere
            stub = e.tmp / "stubs"  # on this harness's PATH only: the v2 scenarios build their own PATH without any agent
            stub.mkdir(exist_ok=True)
            (stub / "claude").write_text("#!/bin/sh\nexit 0\n")
            (stub / "claude").chmod(0o755)
            e.path = os.pathsep.join([str(stub), e.path])
            e.env["PATH"] = e.path
        needs_servers = any(s[0] in "PRMF" or (s in lib.V2_NEEDS_SERVERS or s.startswith(("V3-", "LOOK-"))) for s in ids)
        if needs_servers:
            if a.mode == "local":
                bins = json.loads(a.bins)
                e.pub, e.rel = lib.start_local(e, tmp, bins, e.used_ports)
            else:
                e.pub, e.rel = live_servers(e)
                if e.pub is None:
                    for s in ids:
                        if s[0] in "PRMF" or (s in lib.V2_NEEDS_SERVERS or s.startswith(("V3-", "LOOK-"))):
                            print(f"{s:<5} SKIP  live servers are not up")
                    ids = [s for s in ids if not (s[0] in "PRMF" or (s in lib.V2_NEEDS_SERVERS or s.startswith(("V3-", "LOOK-"))))]
        res = run_scenarios(e, ids, out_md)
    finally:
        for fn in reversed(e.cleanup):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        stop_automation(e)
        for pid in e.pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        time.sleep(0.5)
        for pid in e.pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    leaked = leaked_servers(tmp)
    if leaked:
        print(f"LEAK: {len(leaked)} add-on server(s) still running in {tmp}; ended: {leaked}")
        res["LEAK"] = "FAIL"
    jobs = leaked_jobs(tmp)
    if jobs:
        print(f"LEAK: {len(jobs)} services job(s) of {tmp} left in the account; booted out, files removed: {jobs}")
        res["LEAK"] = "FAIL"
    n = {k: sum(1 for v in res.values() if v == k) for k in ("PASS", "FAIL", "SKIP", "XFAIL")}
    summary = f"\nSUMMARY {a.mode}: {n['PASS']} pass, {n['FAIL']} fail, {n['SKIP']} skip, {n['XFAIL']} xfail (known bugs)"
    print(summary)
    with open(out_md, "a") as f:
        f.write(summary + "\n")
    print(f"results: {out_md}")
    return 1 if n["FAIL"] else 0


def leaked_servers(tmp: Path) -> list[int]:
    """Add-on servers (orch_dashboard, orch_factory ...) whose folder is under this run's temp root or under
    a folder a scenario made outside it (lib.EXTRA_ROOTS); they are ended here and the run fails (LEAK)."""
    found = []
    for pid, cmd in lib.orch_processes_under([tmp, *lib.EXTRA_ROOTS]):
        found.append(pid)
        print(f"LEAK pid {pid}: {cmd[:160]}")
    lib.end_processes(found)
    return found


def leaked_jobs(tmp: Path) -> list[str]:
    """Services jobs (launchd / systemd --user) whose files lie under this run's temp root or a folder a scenario made
    outside it: launchd keeps such a job after its test home is deleted (ORCH-3334). Booted out here; the run fails."""
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "workspace" / "tests" / "svc_guard.py"
    spec = importlib.util.spec_from_file_location("svc_guard", path)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    return guard.sweep([tmp, *lib.EXTRA_ROOTS])


def stop_automation(e: E) -> None:
    for wsd in (e.ws_dir.glob("*") if e.ws_dir.exists() else []):
        pidf = wsd / ".orch" / "addons" / "automation" / "automation.pid"
        if pidf.exists():
            try:
                os.kill(int(pidf.read_text().strip()), signal.SIGTERM)
            except (OSError, ValueError):
                pass


def live_servers(e: E):
    pu, rl = "https://publish.severin.io", "https://relay.severin.io"
    for u in (pu, rl):
        try:
            if http("GET", u + "/health", timeout=10).status != 200:
                print(f"live: {u}/health not 200")
                return None, None
        except OSError as ex:
            print(f"live: {u}/health failed: {ex!r}")
            return None, None
    host = os.environ.get("E2E_VPS", "root@hostinger-vps.nb.severin.io")
    key = os.path.join(os.environ.get("E2E_REAL_HOME", ""), ".ssh", "hostinger-vps_ed25519")
    base = ["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={os.environ.get('E2E_REAL_HOME', '')}/.ssh/known_hosts", host]
    def admin(port, tok_env, tokfile):
        url = f"http://hostinger-vps.nb.severin.io:{port}"
        tok = os.environ.get(tok_env)
        if tok:  # direct over the private network (token from Proton Pass, passed by run.sh)
            try:
                if http("GET", url + "/admin/api/workspaces", {"X-Orch-Admin": tok}, timeout=5).status == 200:
                    return Admin(url, tok)
            except OSError:
                pass
        return Admin(url, None, {"cmd": base, "tokenfile": tokfile})  # fallback: curl on the VPS over ssh

    pa = admin(8411, "E2E_PUBLISH_ADMIN_TOKEN", "/etc/orch-publish/admin-token")
    ra = admin(8412, "E2E_RELAY_ADMIN_TOKEN", "/etc/orch-relay/admin-token")
    return lib.Server("publish", pu, pa.base, pa), lib.Server("relay", rl, ra.base, ra)


if __name__ == "__main__":
    sys.exit(main())
