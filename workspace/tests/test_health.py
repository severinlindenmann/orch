"""Does everything a helper needs still work (health.py, `orch logins`): a few facts and nothing else."""

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from orch import adapters, cli_health, health, keystore, runs
from orch.errors import Refused

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
CLAUDE = {"command": ["claude", "auth", "status", "--json"], "works": "loggedIn", "ends": "loginExpiresAt"}
HIDDEN = "other-text-of-the-answer-that-must-not-appear"


def _answers(monkeypatch, stdout, seen=None, code=0):
    def fake(argv, **kw):
        if seen is not None:
            seen.append((argv, kw))
        return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr=HIDDEN)

    monkeypatch.setattr(health.subprocess, "run", fake)


@pytest.mark.parametrize(
    ("value", "want"),
    [
        ("2026-11-17T21:24:57.990Z", "2026-11-17T21:24:57Z"),
        ("2026-11-17T22:24:57+01:00", "2026-11-17T21:24:57Z"),
        ("2026-11-17T21:24:57", "2026-11-17T21:24:57Z"),
        (1794950697, "2026-11-17T21:24:57Z"),
        (1794950697990, "2026-11-17T21:24:57Z"),
        (HIDDEN, None),
        ("x" * 41, None),
        (True, None),
        (None, None),
        ({"a": 1}, None),
    ],
)
def test_end_is_a_real_time_or_nothing(value, want):
    assert health._end(value) == want


@pytest.mark.parametrize(
    ("works", "ends", "want"),
    [
        (True, "2026-11-30T00:00:00Z", "works"),
        (True, None, "works"),
        (True, "2026-11-19T12:00:00Z", "soon"),  # exactly WARN_DAYS ahead
        (True, "2026-11-19T12:00:01Z", "works"),
        (True, "2026-11-16T12:00:00Z", "renew"),
        (False, "2026-11-30T00:00:00Z", "renew"),
        (False, None, "renew"),
        (None, None, "unreachable"),
        (None, "2026-11-17T00:00:00Z", "soon"),
    ],
)
def test_state(works, ends, want):
    assert health.state(works, ends, NOW) == want
    assert want in health.STATES


def test_ask_keeps_two_facts_and_runs_the_fixed_command(monkeypatch):
    seen = []
    doc = {
        "loggedIn": True,
        "loginExpiresAt": "2026-11-17T21:24:57.990Z",
        "email": "a@b.example",
        "other": HIDDEN,
    }
    _answers(monkeypatch, json.dumps(doc), seen)
    assert health.ask("/bin/claude", CLAUDE) == (True, "2026-11-17T21:24:57Z")
    argv, kw = seen[0]
    assert argv == ["/bin/claude", "auth", "status", "--json"]
    assert kw["stdin"] == subprocess.DEVNULL and kw["timeout"] == health.TIMEOUT
    assert kw["stderr"] == subprocess.DEVNULL  # error text is never read


@pytest.mark.parametrize("stdout", ["", "not json", "[1]", '"text"', json.dumps({"loggedIn": "yes"})])
def test_ask_unreadable_answer_is_unreachable(monkeypatch, stdout):
    _answers(monkeypatch, stdout)
    assert health.ask("/bin/claude", CLAUDE) == (None, None)


def test_ask_survives_a_tool_that_fails(monkeypatch):
    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1)

    monkeypatch.setattr(health.subprocess, "run", boom)
    assert health.ask("/bin/claude", CLAUDE) == (None, None)


def test_tool_without_end_field(monkeypatch):
    _answers(monkeypatch, json.dumps({"loggedIn": True}))
    assert health.ask("/bin/t", {"command": ["t", "status"], "works": "loggedIn", "ends": None}) == (
        True,
        None,
    )


@pytest.mark.parametrize(("code", "want"), [(0, True), (1, False), (4, False)])
def test_exit_code_recipe_reads_nothing_the_command_prints(monkeypatch, code, want):
    seen = []
    _answers(monkeypatch, HIDDEN, seen, code)
    assert health.ask("/bin/gh", {"command": ["gh", "auth", "status"], "works": None}) == (want, None)
    assert seen[0][1]["stdout"] == subprocess.DEVNULL and seen[0][1]["stderr"] == subprocess.DEVNULL


@pytest.mark.parametrize(
    ("name", "doc", "ok"),
    [
        ("databricks", {"label": "databricks", "command": ["databricks", "auth", "describe"]}, True),
        ("gh", {"command": ["gh", "auth", "status", "--hostname=github.com"]}, True),
        ("t", {"command": ["t", "s"], "works": "ok", "ends": "until"}, True),
        ("t", {"command": ["t", "s"], "ends": "until"}, False),  # an end time needs a JSON answer
        ("t", {"command": ["/usr/bin/t"]}, False),  # a bare tool name, found on PATH
        ("t", {"command": ["t", "$(rm -rf x)"]}, False),
        ("t", {"command": ["t", "a b"]}, False),
        ("t", {"command": "t status"}, False),
        ("t", {"command": ["bash", "-c", "x"]}, False),  # never a shell or a script runner
        ("t", {"command": ["python3", "x.py"]}, False),
        ("t", {"command": ["PowerShell.exe", "x"]}, False),
        ("t", {"command": ["python3.12", "x.py"]}, False),
        ("t", {"command": ["bash5", "x"]}, False),
        ("t", {"command": ["git", "status"]}, False),
        ("t", {"command": ["timeout", "5", "x"]}, False),
        ("t", {"command": ["databricks2", "auth", "describe"]}, True),
        ("t", {"command": []}, False),
        ("t", {"command": ["t"] * 10}, False),
        ("T!", {"command": ["t"]}, False),
        ("t", {"command": ["t"], "label": "x\nInjected"}, False),
        ("t", {"command": ["t"], "works": "a.b"}, True),  # a short path (ORCH-48)
        ("t", {"command": ["t"], "works": "a..b"}, False),
        ("t", {"command": ["t"], "how": "x\nInjected"}, False),
        ("wiki", {"command": ["t"], "kind": "connection"}, True),
        ("pay", {"command": ["t"], "kind": "key"}, True),
        ("t", {"command": ["t"], "kind": "secret"}, False),  # only login, connection or key
    ],
)
def test_workspace_recipe_shape(name, doc, ok):
    assert (health._recipe(name, doc) is not None) == ok


def _own(proj, checks):
    keystore.record_write(proj, "checks", {"checks": checks})


@pytest.fixture
def tools(monkeypatch):
    """claude and gh look installed; claude answers box["doc"], gh exits box["gh"]."""
    box = {"doc": {"loggedIn": True, "loginExpiresAt": "2026-11-17T21:24:57.990Z", "other": HIDDEN}, "gh": 0}
    monkeypatch.setattr(health.shutil, "which", lambda b: f"/bin/{b}" if b in ("claude", "gh") else None)

    def fake(argv, **kw):
        if argv[0] == "/bin/gh":
            return subprocess.CompletedProcess(argv, box["gh"], stdout=None, stderr=None)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(box["doc"]), stderr=HIDDEN)

    monkeypatch.setattr(health.subprocess, "run", fake)
    return box


def test_stops_counts_a_ticket_whose_start_failed(proj, run, new_ticket, tools):
    """ORCH-1687: three cards said "could not start" while the login banner said it stops 1 ticket. A failed
    start leaves no run record, so the chosen helper names those tickets too; another helper does not."""
    from orch import tickets

    failed = new_ticket("Thank-you notes")
    other = new_ticket("Not started")
    tickets.set_status(proj, failed, "active", by="human:test")
    tickets.wait_for_start(proj, failed, "Not logged in", by="agent:scheduler")
    assert [t["id"] for t in health.stops(proj, "claude", chosen=True)] == [failed]
    assert health.stops(proj, "claude") == [] and other != failed


def test_overview_names_the_tickets_that_stop_and_leaks_nothing(proj, run, new_ticket, tools):
    tid = new_ticket("Plan the newsletter")
    other = new_ticket("Idle one")
    runs.claim(proj, tid, "agent:scheduler", "claude", pid=os.getpid())
    rows = health.overview(proj, NOW)
    assert [r["name"] for r in rows] == ["claude"]
    r = rows[0]
    assert (r["state"], r["ends_at"], r["helper"]) == ("soon", "2026-11-17T21:24:57Z", "claude")
    assert [t["id"] for t in r["stops"]] == [tid] and other not in json.dumps(rows)
    assert r["stops"][0]["title"] == "Plan the newsletter"
    assert set(r) == {
        "checked_at",
        "name",
        "label",
        "kind",
        "state",
        "ends_at",
        "helper",
        "chosen",
        "stops",
        "renew",
        "key",
        "how",
        "sign_in",
        "worked",
    }
    assert r["renew"] is True and r["key"] is None  # orch can start the Claude Code sign-in (ORCH-46)
    assert HIDDEN not in json.dumps(rows)


def test_workspace_recipes_join_and_never_replace_a_helper_tool(proj, tools):
    _own(
        proj,
        {
            "gh": {"label": "GitHub", "command": ["gh", "auth", "status"]},
            "databricks": {"command": ["databricks", "auth", "describe"]},
            "claude": {"command": ["gh", "x"]},
            "bad": {"command": ["/bin/sh", "-c", "x"]},
        },
    )
    tools["gh"] = 1
    rows = {r["name"]: r for r in health.overview(proj, NOW)}
    assert list(rows) == ["claude", "gh", "databricks"]
    assert rows["claude"]["helper"] == "claude" and rows["claude"]["state"] == "soon"
    assert (rows["gh"]["label"], rows["gh"]["state"], rows["gh"]["stops"]) == ("GitHub", "renew", [])
    assert rows["databricks"]["state"] == "unreachable"  # set here, but the tool is missing


def test_overview_skips_helper_tools_that_are_not_installed(proj, monkeypatch):
    monkeypatch.setattr(health.shutil, "which", lambda b: None)
    assert health.overview(proj, NOW) == []


def test_recipes_in_the_project_folder_are_never_run(proj, monkeypatch):
    """Only the guarded orch home counts: a recipe file that came with the project files is ignored."""
    monkeypatch.setattr(health.shutil, "which", lambda b: f"/bin/{b}")
    for rel in ("checks.json", "local/checks.json"):
        p = proj / ".orch" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"checks": {"x": {"command": ["x"]}}}), encoding="utf-8")
    assert health.workspace_recipes(proj) == []
    _own(proj, {"x": {"command": ["x"]}})
    assert [r["name"] for r in health.workspace_recipes(proj)] == ["x"]


def test_a_damaged_record_runs_nothing(proj, monkeypatch):
    def bad(root, record):
        raise Refused("A record in the orch folder is unreadable.")

    monkeypatch.setattr(keystore, "record_read", bad)
    assert health.workspace_recipes(proj) == []


def test_check_keeps_the_last_result(proj, tools):
    assert health.last(proj) is None
    doc = health.check(proj, NOW)
    assert doc["checked_at"] == "2026-11-16T12:00:00Z"
    assert health.last(proj) == doc
    assert HIDDEN not in health._path(proj).read_text(encoding="utf-8")


def test_command_text_and_json(proj, run, new_ticket, tools):
    tid = new_ticket("Plan the newsletter")
    runs.claim(proj, tid, "agent:scheduler", "claude", pid=os.getpid())
    tools["doc"] = {"loggedIn": False, "other": HIDDEN}
    code, out, err = run("logins")
    label = adapters.load("claude")["label"]
    assert code == 0
    assert out.startswith(f"{label} is not signed in yet. The helper cannot go on with 1 ticket: ")
    tools["doc"] = {"loggedIn": True}
    assert run("logins")[0] == 0  # it worked once: a later failure stopped working (ORCH-3402)
    tools["doc"] = {"loggedIn": False, "other": HIDDEN}
    code, out, err = run("logins")
    assert code == 0, err
    assert out.startswith(f"The {label} login no longer works. The helper cannot go on with 1 ticket: ")
    assert "Plan the newsletter" in out and "Renew or Replace on the dashboard warning" in out + err
    assert HIDDEN not in out + err
    code, out, err = run("logins", "--json")
    doc = json.loads(out)
    assert code == 0 and doc["items"][0]["state"] == "renew" and HIDDEN not in out + err


def test_command_with_nothing_set(proj, run, monkeypatch):
    monkeypatch.setattr(health.shutil, "which", lambda b: None)
    code, out, err = run("logins")
    assert code == 0 and cli_health.NONE_SET in out


@pytest.mark.parametrize(
    ("row", "want"),
    [
        ({"state": "works", "ends_at": None, "stops": [], "chosen": True}, "The Tool login works."),
        (
            {"state": "renew", "ends_at": None, "stops": [], "chosen": False, "kind": "connection"},
            "The Tool connection no longer works. Renew it.",
        ),
        (
            {"state": "unreachable", "ends_at": None, "stops": [], "chosen": True},
            "Tool did not answer, so orch cannot tell whether its login works.",
        ),
        (
            {"state": "renew", "ends_at": None, "stops": [], "chosen": True},
            "The Tool login no longer works. No new work starts until it is renewed.",
        ),
        (
            {"state": "renew", "ends_at": None, "stops": [], "chosen": False},
            "The Tool login no longer works. Renew it.",
        ),
    ],
)
def test_line(row, want):
    assert cli_health.line({"label": "Tool", **row}) == want


def test_line_for_a_login_that_never_worked_says_not_signed_in_yet():
    """ORCH-3402: nothing ran out on a fresh install: the line says to sign in, never "no longer works"."""
    row = {"label": "Codex", "state": "renew", "ends_at": None, "stops": [], "chosen": True, "worked": False}
    assert cli_health.line(row) == "Codex is not signed in yet. No new work starts until you sign in."
    assert cli_health.line({**row, "chosen": False}) == "Codex is not signed in yet. Sign in."
    assert cli_health.line({**row, "worked": True}).startswith("The Codex login no longer works.")


def test_line_soon_names_the_time_and_the_tickets():
    stops = [{"key": "DM-1", "title": "A"}, {"key": "DM-2", "title": "B"}]
    row = {
        "label": "Tool",
        "state": "soon",
        "ends_at": "2030-01-05T10:00:00Z",
        "stops": stops,
        "chosen": False,
    }
    line = cli_health.line(row)
    assert line.startswith("The Tool login runs out ") and "5 Jan" in line
    assert line.endswith(" The helper then stops on 2 tickets: DM-1 A; DM-2 B.")


def test_line_ran_out_names_the_time():
    row = {"label": "Tool", "state": "renew", "ends_at": "2020-01-05T10:00:00Z", "stops": [], "chosen": False}
    line = cli_health.line(row)
    assert line.startswith("The Tool login ran out ") and "5 Jan" in line and line.endswith("Renew it.")


@pytest.fixture
def spawned(monkeypatch):
    """soon() may start a check: record it instead of running the real tools."""
    calls = []
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK", raising=False)
    monkeypatch.setattr(health.subprocess, "Popen", lambda argv, **kw: calls.append((argv, kw)))
    return calls


def test_soon_checks_again_only_when_stale_and_not_too_often(proj, tools, spawned):
    t0 = NOW.timestamp()
    assert health.soon(proj, now=t0) is True  # never checked
    assert health.soon(proj, now=t0 + 5) is False  # one background check at a time
    argv, kw = spawned[0]
    assert argv[-3:] == ["logins", "--json", "--due-only"] and kw["env"]["ORCH_ROOT"] == str(proj)
    assert kw["stdout"] == subprocess.DEVNULL and kw["stdin"] == subprocess.DEVNULL
    health.check(proj, NOW)  # the background check wrote its result
    later = t0 + health.ASK_EVERY + 1
    assert health.soon(proj, now=later) is False  # fresh result: nothing to do
    assert health.soon(proj, now=later, force=True) is True  # a helper failed for lack of a login
    assert health.soon(proj, now=t0 + health.CHECK_EVERY + 200) is True  # stale again
    assert len(spawned) == 3


def test_soon_is_off_in_tests_and_never_raises(proj, monkeypatch):
    monkeypatch.setenv("ORCH_NO_HEALTH_CHECK", "1")
    assert health.soon(proj, force=True) is False
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")

    def boom(*a, **kw):
        raise OSError("no")

    monkeypatch.setattr(health.subprocess, "Popen", boom)
    assert health.soon(proj, force=True) is False


def test_a_failed_start_for_lack_of_a_login_checks_at_once(proj, monkeypatch):
    seen = []
    monkeypatch.setattr(health, "soon", lambda root, **kw: seen.append(kw))
    log = proj / ".orch/run/logs/start.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("Error: not logged in\n", encoding="utf-8")
    assert runs.start_failure_reason(proj, {"agent": "", "log": ".orch/run/logs/start.log"}) == "no login"
    assert seen == [{"force": True}]


def test_a_recipe_is_a_login_unless_it_says_otherwise():
    assert health._recipe("t", {"command": ["t"]})["kind"] == "login"
    assert health._recipe("t", {"command": ["t"], "kind": "key"})["kind"] == "key"
    assert all(r["kind"] == "login" for r in health.helper_recipes())


# ------------------------------------------------------------------------------------------ ORCH-48


def test_a_path_reads_every_item_and_the_earliest_end(monkeypatch):
    doc = {
        "profiles": [{"valid": True, "until": "2026-11-20T00:00:00Z"}, {"valid": True, "until": 1794950697}]
    }
    _answers(monkeypatch, json.dumps(doc))
    r = {"command": ["t", "s"], "works": "profiles.*.valid", "ends": "profiles.*.until"}
    assert health.ask("/bin/t", r) == (True, "2026-11-17T21:24:57Z")
    doc["profiles"][1]["valid"] = False
    _answers(monkeypatch, json.dumps(doc))
    assert health.ask("/bin/t", r)[0] is False
    _answers(monkeypatch, json.dumps({"profiles": []}))
    assert health.ask("/bin/t", r)[0] is None  # nothing set: cannot tell


def test_codex_is_checked_by_its_exit_code_and_says_what_to_do():
    rec = {r["name"]: r for r in health.helper_recipes()}["codex"]
    assert rec["command"][1:] == ["login", "status"] and rec["works"] is None
    assert rec["sign_in"] == "codex login" and not rec["how"]
    assert rec["renew"] is True  # ORCH-3732: orch starts its sign-in from the page's Sign in button


def test_known_tools_only_when_installed_and_set_up(proj, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    for k in (
        "XDG_CONFIG_HOME",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_CONFIG_DIR",
        "DATABRICKS_CONFIG_FILE",
        "AZURE_CONFIG_DIR",
        "CLOUDSDK_CONFIG",
        "AWS_CONFIG_FILE",
        "AWS_SHARED_CREDENTIALS_FILE",
        "AWS_PROFILE",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(health.shutil, "which", lambda b: f"/bin/{b}")
    assert health.known_recipes() == []  # installed, but never set up here
    (tmp_path / ".config" / "gh").mkdir(parents=True)
    (tmp_path / ".config" / "gh" / "hosts.yml").write_text("x")
    (tmp_path / ".databrickscfg").write_text("x")
    got = {r["name"]: r for r in health.known_recipes()}
    assert set(got) == {"github", "databricks"} and got["github"]["sign_in"] == "gh auth login"
    monkeypatch.setattr(health.shutil, "which", lambda b: None)
    assert health.known_recipes() == []  # set up, but the tool is gone


def test_add_and_remove_an_own_check(proj):
    r = health.add_recipe(proj, "wiki", {"label": "Wiki", "command": ["wikictl", "ping"], "how": "Ask IT"})
    assert r["how"] == "Ask IT" and [x["name"] for x in health.workspace_recipes(proj)] == ["wiki"]
    with pytest.raises(Refused):
        health.add_recipe(proj, "bad", {"command": ["bash", "-c", "x"]})
    with pytest.raises(Refused):
        health.add_recipe(proj, "github", {"command": ["gh", "x"]})  # a built-in name
    assert health.remove_recipe(proj, "wiki") and not health.remove_recipe(proj, "wiki")


def test_connections_read_only_the_state_word(proj, monkeypatch):
    out = (
        "Checking MCP server health…\n"
        f"wiki: https://x.example/mcp - ✔ Connected {HIDDEN}\n"
        "mail: npx mail-mcp - ! Needs authentication\n"
        "other: x - ✘ Failed to connect\n"
        "unlisted: x - ✔ Connected\n"
    )
    _answers(monkeypatch, out)
    got = health._conn_states(proj, "/bin/claude", ["mcp", "list"], ["wiki", "mail", "other"])
    assert got == {"wiki": "connected", "mail": "needs authentication", "other": "failed"}


def test_line_says_what_to_do_when_orch_cannot_renew():
    row = {"label": "GitHub", "state": "renew", "ends_at": None, "stops": [], "chosen": False}
    assert cli_health.line({**row, "how": "Run: gh auth login"}).endswith(
        "no longer works. Run: gh auth login"
    )
    assert cli_health.line({**row, "how": "x", "renew": True}).endswith("Renew it.")


def test_logins_add_and_remove_command(proj, run):
    code, out, _ = run(
        "logins", "add", "wiki", "--label", "Wiki", "--command", "wikictl ping", "--how", "Ask IT"
    )
    assert code == 0 and "Wiki" in out
    code, out, err = run("logins", "add", "bad", "--command", "bash -c x")
    assert code == 2
    code, out, _ = run("logins", "remove", "wiki")
    assert code == 0 and "no longer checks wiki" in out


# ------------------------------------------------------------------------------------------------ ORCH-218


def test_every_known_tool_names_its_sign_in_command(proj, monkeypatch, tmp_path):
    """Azure CLI, gcloud, aws, databricks and GitHub each name the terminal command that signs in again."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setattr(health.shutil, "which", lambda b: f"/bin/{b}")
    for f in (
        ".azure/azureProfile.json",
        ".config/gcloud/credentials.db",
        ".aws/config",
        ".databrickscfg",
        ".config/gh/hosts.yml",
    ):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x")
    got = {r["name"]: r["sign_in"] for r in health.known_recipes()}
    assert got == {
        "github": "gh auth login",
        "databricks": "databricks auth login",
        "azure": "az login",
        "gcloud": "gcloud auth login",
        "aws": "aws sso login",
    }
    # the exit code answers for the new ones: what they print (a token for gcloud) is never read
    by = {r["name"]: r for r in health.known_recipes()}
    assert all(by[n]["works"] is None for n in ("azure", "gcloud", "aws"))


def test_an_own_check_can_say_how_to_sign_in(proj, run):
    r = health.add_recipe(
        proj,
        "sf",
        {
            "label": "Salesforce",
            "command": ["sf", "org", "display"],
            "sign_in": "sf org login web --alias prod",
        },
    )
    assert r["sign_in"] == "sf org login web --alias prod"
    for bad in ("sf login; rm -rf ~", "sf $(x)", "sf `x`", "a\nb", "x" * 121, "  "):
        with pytest.raises(Refused):
            health.add_recipe(proj, "bad", {"command": ["sf", "x"], "sign_in": bad})
    code, out, _ = run(
        "logins", "add", "vault", "--command", "vault token lookup", "--sign-in", "vault login -method=oidc"
    )
    assert code == 0
    assert {x["name"]: x["sign_in"] for x in health.workspace_recipes(proj)}[
        "vault"
    ] == "vault login -method=oidc"


def test_the_line_names_the_sign_in_command():
    row = {"label": "Azure CLI", "state": "renew", "ends_at": None, "stops": [], "chosen": False}
    assert cli_health.line({**row, "sign_in": "az login"}).endswith(
        "no longer works. Open a terminal and run: az login"
    )
    assert cli_health.line({**row, "sign_in": "az login", "how": "Ask IT."}).endswith("Ask IT.")
    assert health.how_words({"sign_in": "az login"}) == "Open a terminal and run: az login"


def test_only_the_helper_this_workspace_uses_shows(proj, new_ticket, monkeypatch):
    """ORCH-833: claude is chosen here; codex is installed on the computer but unused, so its expired login
    never warns. While a run here works with codex, its login shows again."""
    from orch import config

    config.set_key(proj, "workspace", "agent", "claude")
    monkeypatch.setattr(health.shutil, "which", lambda b: f"/bin/{b}" if b in ("claude", "codex") else None)

    def fake(argv, **kw):
        if argv[0] == "/bin/codex":
            return subprocess.CompletedProcess(argv, 1, stdout=None, stderr=None)
        doc = {"loggedIn": True, "loginExpiresAt": "2026-12-17T21:24:57Z"}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(doc), stderr=None)

    monkeypatch.setattr(health.subprocess, "run", fake)
    rows = health.overview(proj, NOW)
    assert [(r["name"], r["chosen"]) for r in rows] == [("claude", True)]
    tid = new_ticket("Review the diff")
    runs.claim(proj, tid, "agent:scheduler", "codex", pid=os.getpid())
    rows = {r["name"]: r for r in health.overview(proj, NOW)}
    assert list(rows) == ["claude", "codex"] and rows["codex"]["state"] == "renew"
    assert [t["id"] for t in rows["codex"]["stops"]] == [tid]
    # a custom helper command has no login of its own: every installed helper shows, as before ORCH-833
    from orch import adapters

    real_load = adapters.load
    monkeypatch.setattr(adapters, "chosen", lambda root: "my-helper")
    monkeypatch.setattr(
        adapters,
        "load",
        lambda name, *a, **k: {"adapter": name} if name == "my-helper" else real_load(name, *a, **k),
    )
    assert {"claude", "codex"} <= {r["name"] for r in health.overview(proj, NOW)}


@pytest.mark.parametrize("env", [{"ORCH_AGENT": "claude"}, {"ORCH_RUN": "r_abcdefgh"}])
def test_a_helper_cannot_add_or_remove_a_check_recipe(proj, run, monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert run("logins", "add", "wiki", "--command", "wikictl ping")[0] == 2
    assert run("logins", "remove", "wiki")[0] == 2
    with pytest.raises(Refused, match="Only a person"):
        health.add_recipe(proj, "wiki", {"command": ["wikictl", "ping"]}, by="agent:x")
    with pytest.raises(Refused, match="Only a person"):
        health.remove_recipe(proj, "wiki", by="agent:x")


def test_connection_check_runs_outside_the_workspace(proj, monkeypatch):
    seen = {}

    def fake(argv, **kw):
        seen["cwd"] = kw["cwd"]
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(health.subprocess, "run", fake)
    health.conn_list(proj, "/bin/claude", ["mcp", "list"])
    assert Path(seen["cwd"]).resolve() != Path(proj).resolve()


# ---- ORCH-3154: the check folder of orch's own, "not checked", local tools, one more try

TRUST = {
    "file": "{home}/.claude.json",
    "home_env": "CLAUDE_CONFIG_DIR",
    "path": ["projects", "{folder}", "hasTrustDialogAccepted"],
}
NOT_CHECKED = "pw: npx @playwright/mcp@latest - - Not checked (folder not trusted; run `claude` here)\n"


def _tool_settings(monkeypatch, doc='{"userID": "u", "projects": {"/other": {"allowedTools": []}}}'):
    """The helper tool's own settings file in the faked account home."""
    from orch import home as orch_home

    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("USERPROFILE" if os.name == "nt" else "HOME", str(orch_home.account_home()))
    f = orch_home.account_home() / ".claude.json"
    if doc is not None:
        f.write_text(doc, encoding="utf-8")
    return f


def _mark(f, folder):
    return ((json.loads(f.read_text(encoding="utf-8")).get("projects") or {}).get(folder) or {}).get(
        "hasTrustDialogAccepted"
    )


def test_the_check_runs_in_orchs_own_empty_folder_marked_for_the_tool(proj, monkeypatch):
    """Not the temp folder (the tool tests no local connection there) and never the project folder."""
    from orch import home as orch_home

    f, seen = _tool_settings(monkeypatch), []
    _answers(monkeypatch, "", seen)
    health.conn_list(proj, "/bin/claude", ["mcp", "list"], TRUST)
    cwd = Path(seen[0][1]["cwd"])
    assert cwd == Path(os.path.realpath(orch_home.guarded_home(proj) / "conn-check"))
    assert cwd.is_dir() and not list(cwd.iterdir())
    assert Path(os.path.realpath(proj)) not in [cwd, *cwd.parents]
    assert cwd != Path(os.path.realpath(health.tempfile.gettempdir()))
    if os.name == "posix":
        assert cwd.stat().st_mode & 0o777 == 0o700
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert _mark(f, cwd.as_posix()) is True
    assert doc["userID"] == "u" and doc["projects"]["/other"] == {"allowedTools": []}  # nothing else changed
    assert set(doc["projects"]) == {"/other", cwd.as_posix()}  # the temp and project folders are never marked
    before = f.stat().st_mtime_ns
    health.conn_list(proj, "/bin/claude", ["mcp", "list"], TRUST)
    assert f.stat().st_mtime_ns == before  # already marked: the tool's file is not written again
    assert not f.with_name(".claude.json.lock").exists()


def test_setup_makes_the_check_folder_and_marks_it(proj, monkeypatch):
    from orch import home as orch_home
    from orch import init as init_mod

    f = _tool_settings(monkeypatch)
    monkeypatch.setattr(health.shutil, "which", lambda b: "/bin/" + b if b == "claude" else None)
    init_mod.init(proj)
    folder = Path(os.path.realpath(orch_home.guarded_home(proj) / "conn-check"))
    assert folder.is_dir() and _mark(f, folder.as_posix()) is True
    monkeypatch.setattr(orch_home, "check_dir", lambda root: (_ for _ in ()).throw(OSError("full")))
    health.prepare(proj)  # never raises


def test_the_built_in_helper_names_where_its_folder_mark_goes():
    assert adapters.load("claude")["connection_check"]["trust"] == TRUST


@pytest.mark.parametrize("doc", [None, "not json", "[1]", '{"projects": 3}', '{"projects": {}} trailing'])
def test_a_settings_file_orch_cannot_read_as_the_tools_own_is_left_alone(proj, monkeypatch, doc):
    f, seen = _tool_settings(monkeypatch, doc), []
    _answers(monkeypatch, "", seen)
    assert health.trust_folder(Path(proj), TRUST) is False
    health.conn_list(proj, "/bin/claude", ["mcp", "list"], TRUST)  # the check still runs
    assert len(seen) == 1
    assert (f.read_text(encoding="utf-8") if f.exists() else None) == doc


def test_the_mark_waits_while_the_tool_writes_its_settings(proj, monkeypatch, tmp_path):
    f = _tool_settings(monkeypatch)
    lock = f.with_name(".claude.json.lock")
    lock.mkdir()
    assert health.trust_folder(tmp_path, TRUST) is False and "hasTrust" not in f.read_text(encoding="utf-8")
    old = health.time.time() - 2 * health.TRUST_LOCK_OLD
    os.utime(lock, (old, old))  # a lock left behind long ago no longer holds the mark back
    assert health.trust_folder(tmp_path, TRUST) is True and not lock.exists()  # taken over, then given back
    assert _mark(f, Path(os.path.realpath(tmp_path)).as_posix()) is True


def test_the_mark_never_clobbers_a_write_made_meanwhile(proj, monkeypatch, tmp_path):
    f = _tool_settings(monkeypatch)
    orig = health.Path.read_bytes
    calls = {"n": 0}

    def changed_on_second_read(self):
        out = orig(self)
        if self == Path(os.path.realpath(f)):
            calls["n"] += 1
            if calls["n"] == 2:  # the check right before the replace sees the tool's new content
                f.write_text('{"theme": "dark"}', encoding="utf-8")
                return orig(self)
        return out

    monkeypatch.setattr(health.Path, "read_bytes", changed_on_second_read)
    assert health.trust_folder(tmp_path, TRUST) is False
    assert json.loads(f.read_text(encoding="utf-8")) == {"theme": "dark"}


def test_the_mark_follows_the_tools_own_settings_folder(proj, monkeypatch, tmp_path):
    f = _tool_settings(monkeypatch)
    own = tmp_path / "own"
    own.mkdir()
    (own / ".claude.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(own))
    assert health.trust_folder(tmp_path, TRUST) is True
    assert _mark(own / ".claude.json", Path(os.path.realpath(tmp_path)).as_posix()) is True
    assert "hasTrust" not in f.read_text(encoding="utf-8")


def _rows(proj, monkeypatch, answers, items=None):
    """connection_rows with the helper's list answering `answers` in turn (the last one again after that)."""
    from orch import inventory

    items = items or [
        {"name": "pw", "transport": "stdio", "shadowed": False},
        {"name": "wiki", "transport": "http", "shadowed": False},
    ]
    calls = []

    def fake(argv, **kw):
        calls.append(argv)
        out = answers[min(len(calls), len(answers)) - 1]
        if out is None:
            raise subprocess.TimeoutExpired(argv, 1)
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    monkeypatch.setattr(health.subprocess, "run", fake)
    monkeypatch.setattr(health.shutil, "which", lambda b: "/bin/" + b)
    monkeypatch.setattr(inventory, "connections", lambda root: (items, {}))
    return {r["label"]: r for r in health.connection_rows(proj, "claude", NOW)}, calls


def test_not_checked_is_its_own_state_and_never_cannot_be_reached(proj, monkeypatch):
    rows, calls = _rows(proj, monkeypatch, [NOT_CHECKED + "wiki: https://x.example/mcp - ✔ Connected\n"])
    assert rows["pw"]["state"] == "unchecked" and rows["wiki"]["state"] == "works"
    assert rows["pw"]["how"] == health.UNCHECKED_HOW and rows["pw"]["renew"] is False
    assert len(calls) == 1  # "not checked" is an answer: nothing is asked twice
    said = cli_health.line({**rows["pw"], "stops": []})
    assert said == f"The pw connection was not checked. {health.UNCHECKED_HOW}"
    for word in ("reach", "renew", "login"):
        assert word not in said.lower()
    from orch import phone_alerts

    assert phone_alerts.due([{**rows["pw"], "checked_at": "2026-11-16T12:00:00Z"}], {}) == []


def test_a_connection_the_tool_did_not_name_is_not_checked(proj, monkeypatch):
    """A list that gave no answer in time, twice: nobody knows, so no row says 'cannot be reached'."""
    rows, calls = _rows(proj, monkeypatch, [None])
    assert {r["state"] for r in rows.values()} == {"unchecked"} and len(calls) == 2
    rows, _ = _rows(proj, monkeypatch, ["wiki: https://x.example/mcp - ✔ Connected\n"])
    assert rows["pw"]["state"] == "unchecked" and rows["wiki"]["state"] == "works"


def test_a_slow_first_start_is_asked_once_more_before_a_row_shows(proj, monkeypatch):
    slow = "pw: npx @playwright/mcp@latest - ✘ Failed to connect\nwiki: https://x.example/mcp - ✔ Connected\n"
    fine = "pw: npx @playwright/mcp@latest - ✔ Connected\nwiki: https://x.example/mcp - ✔ Connected\n"
    rows, calls = _rows(proj, monkeypatch, [slow, fine])
    assert rows["pw"]["state"] == "works" and len(calls) == 2
    rows, calls = _rows(proj, monkeypatch, [None, fine])  # no answer in time the first time
    assert rows["pw"]["state"] == "works" and rows["wiki"]["state"] == "works" and len(calls) == 2
    rows, calls = _rows(proj, monkeypatch, [fine])
    assert len(calls) == 1  # everything answers: one question


def test_a_local_tool_that_fails_cannot_be_reached_and_is_never_a_login_to_renew(proj, monkeypatch):
    bad = "pw: npx pw-mcp - ✘ Failed to connect\nwiki: https://x.example/mcp - ✘ Failed to connect\n"
    rows, calls = _rows(proj, monkeypatch, [bad])
    assert len(calls) == 2  # once more, never a third time
    assert rows["pw"]["state"] == "unreachable" and rows["pw"]["how"] is None and rows["pw"]["renew"] is False
    assert rows["wiki"]["state"] == "renew"  # an outside service keeps its words
    said = cli_health.line({**rows["pw"], "stops": []})
    assert "connection" in said and "renew" not in said.lower() and "login" not in said.lower()
    needs = "pw: npx x - ! Needs authentication\n"
    rows, _ = _rows(proj, monkeypatch, [needs])
    assert rows["pw"]["state"] == "renew"  # the tool itself asked for a sign-in
    assert "sign in to pw" in rows["pw"]["how"]


def test_the_mark_goes_where_the_tool_reads_it_not_into_the_account_home(proj, monkeypatch, tmp_path):
    """A run with its own home (a test, a fresh install check) marks that home's settings: the tool started
    with that home reads them there, and the account's real settings stay untouched (ORCH-3154)."""
    real = _tool_settings(monkeypatch)
    before = real.read_text(encoding="utf-8")
    own = tmp_path / "own-home"
    own.mkdir()
    (own / ".claude.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("USERPROFILE" if os.name == "nt" else "HOME", str(own))
    assert health.trust_folder(tmp_path, TRUST) is True
    assert _mark(own / ".claude.json", Path(os.path.realpath(tmp_path)).as_posix()) is True
    assert real.read_text(encoding="utf-8") == before


def test_a_login_that_never_worked_is_told_apart_from_one_that_stopped(proj, tools):
    """ORCH-3402: a first check that fails is "never signed in"; once it passed, a later failure stopped
    working, also across a run that kept the row as it was. Only logins carry the fact."""
    _own(proj, {"gh": {"label": "GitHub", "command": ["gh", "auth", "status"], "kind": "key"}})
    tools["doc"] = {"loggedIn": False}
    tools["gh"] = 1
    rows = {r["name"]: r for r in health.check(proj, NOW)["items"]}
    assert (rows["claude"]["state"], rows["claude"]["worked"]) == ("renew", False)
    assert health.never_signed_in(rows["claude"])
    assert "worked" not in rows["gh"] and not health.never_signed_in(rows["gh"])
    health.check(proj, NOW)  # still never signed in on the next check
    assert health.never_signed_in(health.last(proj)["items"][0])
    tools["doc"] = {"loggedIn": True}
    assert health.check(proj, NOW)["items"][0]["worked"] is True
    tools["doc"] = {"loggedIn": False}
    claude = health.check(proj, NOW)["items"][0]
    assert (claude["state"], claude["worked"]) == ("renew", True) and not health.never_signed_in(claude)
    kept = health.check(proj, NOW, due_only=True)["items"][0]  # within its interval: kept as it was
    assert kept["worked"] is True


@pytest.mark.parametrize(
    ("prev", "state", "want"),
    [
        (None, "renew", False),
        (None, "unreachable", False),
        (None, "works", True),
        (None, "soon", True),
        ({"state": "renew", "worked": False}, "renew", False),
        ({"state": "works", "worked": True}, "renew", True),
        ({"state": "renew"}, "renew", True),  # a row from before ORCH-3402: keeps the words people saw
    ],
)
def test_worked_once(prev, state, want):
    assert health.worked_once(prev, state) is want


@pytest.mark.parametrize("state", ["works", "renew", "soon", "unchecked"])
def test_a_label_that_ends_in_its_kind_is_not_said_twice(state):
    """ORCH-6531: `orch logins` said "The Printer login login works."."""
    from orch import cli_health

    row = {"label": "Printer login", "kind": "login", "ends_at": None, "stops": [], "state": state,
           "chosen": False, "name": "printer"}  # fmt: skip
    assert "The Printer login " in cli_health.line(row) and "login login" not in cli_health.line(row)
    assert "The GitHub login " in cli_health.line({**row, "label": "GitHub"})
