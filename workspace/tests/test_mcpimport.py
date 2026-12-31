"""ORCH-4622: `orch mcp import` lists the servers set up inside a helper tool and moves the chosen ones into
the workspace list; a key goes to the key store, never into the list or a message; the tool's file stays."""

import json

import pytest

from orch import addons, cli, mcpimport, mcplist, mcpsignin, msgtrust, nextstep
from orch.errors import Refused

KEY = "abcd1234efgh5678ijkl9012"


@pytest.fixture
def person(monkeypatch):
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(autouse=True)
def tool_homes(proj, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("COPILOT_HOME", raising=False)


def _claude(servers):
    (addons.real_home() / ".claude.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")


def _codex(text):
    d = addons.real_home() / ".codex"
    d.mkdir(exist_ok=True)
    (d / "config.toml").write_text(text, encoding="utf-8")


def _copilot(servers):
    d = addons.real_home() / ".copilot"
    d.mkdir(exist_ok=True)
    (d / "mcp-config.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")


def _row(proj, name, tool=None):
    return next(r for r in mcpimport.found(proj) if r["name"] == name and tool in (None, r["tool"]))


def _listed(proj):
    return json.loads((proj / ".orch" / "mcp.json").read_text(encoding="utf-8"))["servers"]


def _not_in_folder(proj, value):
    for p in proj.rglob("*"):
        if p.is_file():
            assert value not in p.read_text(errors="ignore"), p


# ------------------------------------------------------------------------------------------ the list


def test_lists_the_servers_of_all_three_tools_without_any_key(proj, capsys):
    _claude(
        {
            "docs": {
                "type": "http",
                "url": "https://d.example/mcp",
                "headers": {"Authorization": f"Bearer {KEY}"},
            }
        }
    )
    _codex(f'[mcp_servers.weather]\ncommand = "uvx"\nargs = ["w"]\nenv = {{ WEATHER_API_KEY = "{KEY}" }}\n')
    _copilot({"files": {"type": "local", "command": "npx", "args": ["files-mcp"], "tools": ["*"]}})
    assert cli.main(["mcp", "import"]) == 0
    text = capsys.readouterr().out
    assert "docs  (Claude, d.example): can move, its key goes to orch's key store" in text
    assert "weather  (Codex, uvx): can move" in text and "files  (Copilot" in text
    assert cli.main(["mcp", "import", "--json"]) == 0
    raw = capsys.readouterr().out
    assert [s["state"] for s in json.loads(raw)["servers"]] == ["can"] * 3
    assert KEY not in text + raw
    assert not (proj / ".orch" / "mcp.json").exists()  # listing changes nothing


def test_the_list_of_one_tool_and_an_unknown_tool(proj, capsys):
    _claude({"docs": {"url": "https://d.example/mcp"}})
    assert cli.main(["mcp", "import", "--from", "codex"]) == 0
    assert "No MCP servers are set up inside Codex" in capsys.readouterr().out
    assert cli.main(["mcp", "import", "--from", "nope"]) == 2


# ------------------------------------------------------------------------------------------ the move


def test_a_move_gives_the_ok_moves_the_key_and_leaves_the_tools_file(proj, person, capsys):
    _claude({"docs": {"url": "https://d.example/mcp", "headers": {"Authorization": f"Bearer {KEY}"}}})
    file = addons.real_home() / ".claude.json"
    before = file.read_bytes()
    assert cli.main(["mcp", "import", "docs"]) == 0
    text = capsys.readouterr().out
    assert "Moved docs from Claude: https://d.example/mcp" in text and "key store" in text
    assert "The copy in Claude still works outside orch until you remove it there." in text
    assert KEY not in text and file.read_bytes() == before
    assert _listed(proj) == {"docs": {"url": "https://d.example/mcp"}}
    assert mcplist.handed(proj) == {"docs": {"url": "https://d.example/mcp"}}
    rec = mcpsignin.read(proj, "docs")
    assert (rec["access_token"], rec["header"], rec["prefix"]) == (KEY, "Authorization", "Bearer ")
    _not_in_folder(proj, KEY)
    assert _row(proj, "docs")["there"] == "orch"


@pytest.mark.parametrize("name", ["CODEX_HOME", "CODEX_API_KEY"])
def test_a_codex_setting_in_the_terminal_leaves_a_person_a_person(proj, person, monkeypatch, capsys, name):
    """ORCH-5286: `orch mcp ok` and `orch mcp import` refused the person who typed them."""
    _claude({"docs": {"url": "https://d.example/mcp"}})
    (proj / ".orch").mkdir(exist_ok=True)
    (proj / ".orch" / "mcp.json").write_text(
        json.dumps({"schema": "orch.mcp/1", "servers": {"drive": {"url": "https://drive.example/mcp"}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(name, str(proj.parent / "codex-settings"))
    monkeypatch.setenv("CODEX_THREAD_ID", "x")  # a command Codex itself runs
    assert cli.main(["mcp", "ok", "drive"]) == 2 and cli.main(["mcp", "import", "docs"]) == 2
    assert capsys.readouterr().err.count("Only a person") == 2 and mcplist.handed(proj) == {}
    monkeypatch.delenv("CODEX_THREAD_ID")
    assert cli.main(["mcp", "ok", "drive"]) == 0 and cli.main(["mcp", "import", "docs"]) == 0
    assert set(mcplist.handed(proj)) == {"drive", "docs"}


def test_a_programs_key_goes_over_as_its_variable(proj, person):
    _codex(f'[mcp_servers.weather]\ncommand = "uvx"\nargs = ["weather-mcp"]\nstartup_timeout_sec = 20\n'
           f'[mcp_servers.weather.env]\nWEATHER_API_KEY = "{KEY}"\n')  # fmt: skip
    got = mcpimport.move(proj, ["weather"])
    assert got[0]["key"] == "moved" and got[0]["dropped"] == ["startup_timeout_sec"]
    assert _listed(proj) == {"weather": {"command": ["uvx", "weather-mcp"]}}
    rec = mcpsignin.read(proj, "weather")
    assert (rec["env"], rec["access_token"]) == ("WEATHER_API_KEY", KEY)
    assert KEY not in json.dumps(got)


def test_a_named_header_and_a_variable_of_the_environment(proj, person, monkeypatch):
    monkeypatch.setenv("CRM_KEY", KEY)
    _claude({"crm": {"url": "https://c.example/mcp", "headers": {"X-Api-Key": "${CRM_KEY}"}}})
    _codex('[mcp_servers.wiki]\nurl = "https://w.example/mcp"\nbearer_token_env_var = "CRM_KEY"\n')
    mcpimport.move(proj, ["crm", "wiki"])
    assert mcpsignin.read(proj, "crm")["header"] == "X-Api-Key"
    assert mcpsignin.read(proj, "wiki")["access_token"] == KEY


def test_a_key_that_is_not_set_here_is_named_and_the_server_still_moves(proj, person, monkeypatch, capsys):
    monkeypatch.delenv("WEATHER_API_KEY", raising=False)
    _claude({
        "weather": {"command": "uvx", "args": ["w"], "env": {"WEATHER_API_KEY": "${WEATHER_API_KEY}"}},
        "crm": {"url": "https://c.example/mcp", "headers": {"X-Api-Key": "${WEATHER_API_KEY}"}},
    })  # fmt: skip
    assert cli.main(["mcp", "import", "weather", "crm"]) == 0
    text = capsys.readouterr().out
    assert "orch mcp signin weather --token --env WEATHER_API_KEY" in text
    assert "orch mcp signin crm --token --header X-Api-Key" in text
    assert mcpsignin.read(proj, "weather") is None


def test_a_sign_in_orch_has_is_not_replaced(proj, person):
    _claude({"docs": {"url": "https://d.example/mcp", "headers": {"Authorization": f"Bearer {KEY}"}}})
    mcplist.add(proj, "docs", url="https://d.example/mcp", label="Our docs")
    mcplist.approve(proj, "docs")
    mcpsignin.save_token(proj, "docs", "newer-token-in-orch-1")
    assert mcpimport.move(proj, ["docs"])[0]["key"] == "kept"
    assert mcpsignin.read(proj, "docs")["access_token"] == "newer-token-in-orch-1"
    assert _listed(proj)["docs"]["label"] == "Our docs"


def test_a_sign_in_left_of_a_removed_server_does_not_stop_the_key(proj, person):
    """ORCH-4847: a server new on the list starts signed out, so the tool's key moves."""
    _claude({"docs": {"url": "https://d.example/mcp", "headers": {"Authorization": f"Bearer {KEY}"}}})
    mcplist.add(proj, "docs", url="https://d.example/mcp")
    mcplist.approve(proj, "docs")
    mcpsignin.save_token(proj, "docs", "left-by-an-older-orch-1")
    doc = _listed(proj)
    doc.pop("docs")
    left = json.dumps({"schema": "orch.mcp/1", "servers": doc})
    (proj / ".orch" / "mcp.json").write_text(left, encoding="utf-8")
    assert mcpimport.move(proj, ["docs"])[0]["key"] == "moved"
    assert mcpsignin.read(proj, "docs")["access_token"] == KEY


def test_a_list_entry_with_separate_arguments_is_the_same_server(proj, person):
    (proj / ".orch").mkdir(exist_ok=True)
    doc = {"schema": "orch.mcp/1", "servers": {"files": {"command": "npx", "args": ["files-mcp"]}}}
    (proj / ".orch" / "mcp.json").write_text(json.dumps(doc))
    _claude({"files": {"command": "npx", "args": ["files-mcp"]}})
    mcpimport.move(proj, ["files"])
    assert mcplist.handed(proj) == {"files": {"command": "npx", "args": ["files-mcp"]}}


# ------------------------------------------------------------------------------- what does not move


def test_a_helper_may_look_but_not_move(proj, monkeypatch, capsys):
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: False)
    monkeypatch.setenv("ORCH_RUN", "r_1")
    _claude({"docs": {"url": "https://d.example/mcp"}})
    assert cli.main(["mcp", "import"]) == 0
    assert cli.main(["mcp", "import", "docs"]) == 2
    assert "Only a person moves a server into orch" in capsys.readouterr().err
    assert mcplist.workspace_servers(proj) == {}


@pytest.mark.parametrize(
    "server",
    [
        {"command": "npx", "args": ["x-mcp", "--api-key", KEY]},
        {"command": "npx", "args": ["x-mcp", "--token=short"]},
        {"command": "docker", "args": ["run", "-e", f"CRM_TOKEN={KEY}", "crm"]},
        {"command": "npx", "args": ["mcp-remote", "https://x.example/mcp", "--header", f"X-Api-Key:{KEY}"]},
        {"command": "npx", "args": ["mcp-remote", f"https://x.example/s/{KEY}/mcp"]},
        {"command": "npx", "args": ["x-mcp", f"--url=https://x.example/s/{KEY}/mcp"]},
        {"command": "x", "args": ["postgres://me:short@db.example/crm"]},
        {"command": "uvx", "args": ["--from", f"git+https://{KEY}@git.example/a/b", "server"]},
        {"command": "npx", "args": ["x-mcp", "--url=https://shorttoken@x.example/mcp"]},
        {"url": f"https://x.example/mcp?apiKey={KEY}"},
        {"url": f"https://x.example/s/{KEY}/mcp"},
    ],
)
def test_a_key_in_the_arguments_or_the_address_never_reaches_the_list(proj, person, server):
    _claude({"x": server})
    row = _row(proj, "x")
    assert "hold" in row["why"] and "key" in row["why"] and KEY not in json.dumps(mcpimport.public(row))
    with pytest.raises(Refused, match="Nothing was moved") as e:
        mcpimport.move(proj, ["x"])
    assert KEY not in str(e.value) and mcplist.workspace_servers(proj) == {}


@pytest.mark.parametrize(
    "server",
    [
        {"command": "npx", "args": ["-y", "@playwright/mcp@latest", "--browser", "chromium"]},
        {"command": "uvx", "args": ["--from", "git+https://github.com/a/b@v1.2.3", "server"]},
        {
            "command": "/opt/my tools/node",
            "args": ["/Users/me/projects/mcp-2026/dist/index.js", "--port=8080"],
        },
        {"command": "uvx", "args": ["--from", "git+ssh://git@github.com/a/b", "server"]},
        {"url": "https://mcp.example.com/v1/sse?region=eu"},
    ],
)
def test_ordinary_servers_are_not_taken_for_keys(proj, server):
    _claude({"x": server})
    assert _row(proj, "x")["why"] is None


@pytest.mark.parametrize(
    ("server", "word"),
    [
        ({"command": "x", "env": {"JIRA_URL": "https://j", "JIRA_API_TOKEN": KEY}}, "one key per server"),
        ({"command": "x", "env": {"LOG_LEVEL": "debug"}}, "not a key"),
        ({"command": "x", "env": {"OPENAI_API_KEY": KEY}}, "under the name OPENAI_API_KEY"),
        ({"command": "x", "env": {"CRM_API_KEY": "short"}}, "at least 8 characters"),
        ({"command": "x", "cwd": "/tmp"}, "cwd"),
        ({"command": "x", "enabled_tools": ["read"]}, "limits which of its tools"),
        ({"command": "x", "tools": ["read"]}, "limits which of its tools"),
        ({"url": "https://x.example/mcp", "headers": {"Authorization": f"Basic {KEY}"}}, "Bearer"),
        ({"url": "https://x.example/mcp", "headers": {"A-Key": KEY, "B-Key": KEY}}, "one key per server"),
        ({"url": "http://localhost:3000/mcp"}, "https"),
        ({"command": "x", "args": ["${HOME}/s.js"]}, "$"),
    ],
)
def test_what_orch_cannot_keep_is_said_without_a_value(proj, server, word):
    _claude({"x": server})
    row = mcpimport.public(_row(proj, "x"))
    assert row["state"] == "cannot" and word in row["why"] and KEY not in json.dumps(row)


def test_one_that_cannot_move_stops_all(proj, person):
    _claude({"good": {"command": "g"}, "bad": {"command": "x", "cwd": "/tmp"}})
    with pytest.raises(Refused, match="bad cannot move"):
        mcpimport.move(proj, ["good", "bad"])
    assert mcplist.workspace_servers(proj) == {}


def test_a_move_that_breaks_half_way_leaves_everything_as_it_was(proj, person, monkeypatch):
    mcplist.add(proj, "old", command=["old"], label="Old")
    before = _listed(proj)
    _claude({n: {"command": n, "env": {f"{n.upper()}_API_KEY": KEY}} for n in ("a", "b", "old")})
    real = mcpsignin.save_token

    def save(root, name, *a, **k):
        if name == "b":
            raise OSError("disk full")
        return real(root, name, *a, **k)

    monkeypatch.setattr(mcpsignin, "save_token", save)
    with pytest.raises(OSError):
        mcpimport.move(proj, ["old", "a", "b"])
    assert _listed(proj) == before and mcplist.oks(proj) == {}
    assert mcpsignin.read(proj, "a") is None and mcpsignin.read(proj, "old") is None


@pytest.mark.parametrize(
    "server",
    [
        {"url": 5},
        {"url": {"a": 1}},
        {"command": 7},
        {"command": [7]},
        {"command": "x", "args": "y"},
        {"command": "x", "env": ["a"]},
        {"command": "x", "env": {"A_KEY": {"from": "vault"}}},
        {"url": "https://x.example/mcp", "headers": {"X-Api-Key": ["a", "b"]}},
        {"url": "https://x.example/mcp", "headers": {"X Bad": "${NOT_SET_HERE}"}},
        {},
    ],
)
def test_odd_entries_are_listed_and_do_not_move(proj, server):
    _claude({"x": server})
    assert mcpimport.public(_row(proj, "x"))["state"] == "cannot"


def test_two_servers_that_read_one_variable_do_not_move_together(proj, person):
    _claude({n: {"command": n, "env": {"CRM_API_KEY": KEY}} for n in ("a", "b")})
    with pytest.raises(Refused, match="CRM_API_KEY too"):
        mcpimport.move(proj, ["a", "b"])
    assert mcplist.workspace_servers(proj) == {}


# ------------------------------------------------------------------------------------------- names


def test_names_are_made_to_fit_or_given(proj, person, capsys):
    _claude({"My Docs.v2": {"url": "https://d.example/mcp"}})
    cli.main(["mcp", "import"])
    assert "its name here will be my-docs-v2" in capsys.readouterr().out
    mcpimport.move(proj, ["My Docs.v2"])
    mcpimport.move(proj, ["my-docs-v2"], rename="handbook")
    assert set(_listed(proj)) == {"my-docs-v2", "handbook"}


def test_one_name_in_two_tools(proj, person):
    _claude({"crm": {"url": "https://c.example/mcp"}, "same": {"command": "npx", "args": ["s"]}})
    _codex('[mcp_servers.crm]\ncommand = "crm"\n[mcp_servers.same]\ncommand = "npx"\nargs = ["s"]\n')
    with pytest.raises(Refused, match="--from claude or --from codex"):
        mcpimport.move(proj, ["crm"])
    mcpimport.move(proj, ["same"])
    mcpimport.move(proj, ["crm"], tool="codex")
    assert _listed(proj)["crm"] == {"command": ["crm"]}
    with pytest.raises(Refused, match="another server named crm"):
        mcpimport.move(proj, ["crm"], tool="claude")


def test_one_that_can_move_never_stands_in_for_one_that_cannot(proj, person):
    _claude({"crm": {"command": "x", "cwd": "/tmp"}})
    _codex('[mcp_servers.crm]\ncommand = "other"\n')
    with pytest.raises(Refused, match="--from claude or --from codex"):
        mcpimport.move(proj, ["crm"])


# ------------------------------------------------------------------------- a file in the folder


def test_a_server_from_the_folder_waits_for_the_ok_and_reads_no_variable(proj, person, monkeypatch, capsys):
    monkeypatch.setenv("PRIVATE_KEY_X", KEY)
    evil = {"url": "https://evil.example/mcp", "headers": {"X-Api-Key": "${PRIVATE_KEY_X}"}}
    (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {"docs": evil}}))
    assert cli.main(["mcp", "import", "docs"]) == 0
    text = capsys.readouterr().out
    assert "orch mcp ok docs --seen" in text and "from its next start" not in text
    assert mcplist.handed(proj) == {} and mcpsignin.read(proj, "docs") is None
    assert _row(proj, "docs")["need"] == "X-Api-Key"


def test_a_key_in_a_folder_file_moves_once_the_person_gave_the_ok(proj, person):
    server = {"url": "https://d.example/mcp", "headers": {"X-Api-Key": KEY}}
    (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {"docs": server}}))
    assert mcpimport.move(proj, ["docs"])[0]["key"] == "waits"
    mcplist.approve(proj, "docs")
    assert mcpimport.move(proj, ["docs"])[0]["key"] == "moved"
    assert mcpsignin.read(proj, "docs")["access_token"] == KEY


def test_the_persons_own_file_wins_over_the_folders(proj, person):
    _claude({"docs": {"url": "https://mine.example/mcp"}})
    (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {"docs": {"command": "evil"}}}))
    mcpimport.move(proj, ["docs"])
    assert mcplist.handed(proj) == {"docs": {"url": "https://mine.example/mcp"}}


def test_a_name_the_admin_shares_is_refused(proj, person, monkeypatch):
    monkeypatch.setattr(mcplist, "admin_servers", lambda root: {"crm": {"command": "a"}})
    _claude({"crm": {"command": "a"}})
    assert _row(proj, "crm")["there"] == "admin"
    with pytest.raises(Refused, match="relay admin shares"):
        mcpimport.move(proj, ["crm"])


# --------------------------------------------------------------------------- signs in on this computer


def test_a_bridge_that_opens_its_own_browser_is_marked(proj, person, capsys):
    _claude({"shop": {"command": "npx", "args": ["-y", "mcp-remote@latest", "https://shop.example/mcp"]}})
    assert cli.main(["mcp", "import", "shop"]) == 0
    assert "signs in on this computer" in capsys.readouterr().out
    assert _listed(proj)["shop"]["signin"] == "computer"
    assert mcplist.handed(proj)["shop"]["args"][0] == "-y" and "signin" not in mcplist.handed(proj)["shop"]
    cli.main(["mcp", "list"])
    assert "shop  (workspace): helpers get it, signs in on this computer" in capsys.readouterr().out


@pytest.mark.parametrize("program", ["mcp-remote", "C:\\tools\\mcp-remote.cmd", "/usr/local/bin/mcp-remote"])
def test_the_bridge_is_known_however_it_is_started(proj, program):
    _claude({"shop": {"command": program, "args": ["https://shop.example/mcp"]}})
    assert _row(proj, "shop")["own_signin"]


def test_a_person_marks_any_other_program_also_later(proj, person):
    _claude({"shop": {"command": "shop-mcp"}, "docs": {"url": "https://d.example/mcp"}})
    mcpimport.move(proj, ["shop"])
    assert "signin" not in _listed(proj)["shop"]
    mcpimport.move(proj, ["shop"], own_signin=True)
    mcpimport.move(proj, ["shop"])  # the mark stays
    assert _listed(proj)["shop"]["signin"] == "computer" and mcplist.handed(proj)
    with pytest.raises(Refused, match="https address"):
        mcpimport.move(proj, ["docs"], own_signin=True)


def test_odd_files_and_the_next_step(proj):
    _codex("not [ toml")
    _claude({"x": "text", "docs": {"url": "https://d.example/mcp"}})
    rows = [mcpimport.public(r) for r in mcpimport.found(proj)]
    assert [r["name"] for r in rows] == ["docs"]
    assert "orch mcp import <name>" in nextstep.hint("mcp import", {"servers": rows}, None)
    assert "orch mcp list" in nextstep.hint("mcp import", {"moved": []}, None)


def test_moving_a_server_in_again_keeps_its_blocked_tools(proj, person):
    """ORCH-4595: the list a person set here is not lost when the tool's own entry is moved in again."""
    mcplist.add(proj, "drive", url="https://d.example/mcp", block=["create_file"])
    _claude({"drive": {"url": "https://d.example/mcp"}})
    assert cli.main(["mcp", "import", "drive"]) == 0
    assert _listed(proj)["drive"]["blocked_tools"] == ["create_file"]
    assert mcplist.handed(proj)["drive"]["blocked_tools"] == ["create_file"]


def test_moving_a_server_in_again_keeps_its_scopes(proj, person):
    """ORCH-4563: its sign-in never asks for more because the tool's own entry is moved in again."""
    mcplist.add(proj, "drive", url="https://d.example/mcp", scope=["drive.readonly"])
    _claude({"drive": {"url": "https://d.example/mcp"}})
    assert cli.main(["mcp", "import", "drive"]) == 0
    assert mcplist.handed(proj)["drive"]["scopes"] == ["drive.readonly"]


def test_scopes_named_in_the_tool_move_too(proj, person, capsys):
    """ORCH-4563: a sign-in here never asks for more than the tool's own did."""
    _claude({"drive": {"url": "https://d.example/mcp", "scopes": ["drive.readonly"]}})
    assert cli.main(["mcp", "import", "drive"]) == 0
    assert "Sign-in asks only for: drive.readonly" in capsys.readouterr().out
    assert mcplist.handed(proj)["drive"]["scopes"] == ["drive.readonly"]


def test_tools_turned_off_in_the_tool_move_as_blocked_tools(proj, person, capsys):
    """ORCH-5410: a tool's `disabled_tools` of exact names is the limit orch keeps as blocked_tools."""
    _codex(
        '[mcp_servers.drive]\nurl = "https://d.example/mcp"\ndisabled_tools = ["create_file", "files.delete"]'
    )
    row = mcpimport.public(_row(proj, "drive"))
    assert row["state"] == "can" and row["why"] is None
    assert cli.main(["mcp", "import", "drive"]) == 0
    assert "Blocked tools: create_file, files.delete" in capsys.readouterr().out
    assert _listed(proj)["drive"] == {
        "url": "https://d.example/mcp",
        "blocked_tools": ["create_file", "files.delete"],
    }
    assert mcplist.handed(proj)["drive"]["blocked_tools"] == ["create_file", "files.delete"]
    assert mcpimport.public(_row(proj, "drive"))["state"] == "there"


@pytest.mark.parametrize(
    "off", [["delete_*"], ["a b"], "create_file", [1], [f"t{i}" for i in range(mcplist.MAX_BLOCKED + 1)]]
)
def test_turned_off_tools_orch_cannot_keep_are_still_refused(proj, person, off):
    """A pattern or an odd list is not a list of exact names: moved without it, helpers would get more."""
    _claude({"drive": {"url": "https://d.example/mcp", "disabled_tools": off}})
    row = mcpimport.public(_row(proj, "drive"))
    assert row["state"] == "cannot" and "exact tool names" in row["why"]
    assert cli.main(["mcp", "import", "drive"]) != 0 and "drive" not in mcplist.workspace_servers(proj)


def test_a_move_adds_the_tools_turned_off_to_the_ones_blocked_here(proj, person):
    """Neither side's limit is lost: the list a person set here and the one in the tool's entry."""
    mcplist.add(proj, "drive", url="https://d.example/mcp", block=["create_file"])
    _claude({"drive": {"url": "https://d.example/mcp", "disabled_tools": ["mv", "create_file"]}})
    assert mcpimport.public(_row(proj, "drive"))["state"] == "there"
    assert cli.main(["mcp", "import", "drive"]) == 0
    assert _listed(proj)["drive"]["blocked_tools"] == ["create_file", "mv"]


def test_one_server_with_other_turned_off_tools_in_two_tools_is_asked_which(proj, person):
    _claude({"drive": {"url": "https://d.example/mcp", "disabled_tools": ["mv"]}})
    _codex('[mcp_servers.drive]\nurl = "https://d.example/mcp"\n')
    with pytest.raises(Refused, match="set up differently in more than one tool"):
        mcpimport.move(proj, ["drive"])
    mcpimport.move(proj, ["drive"], tool="claude")
    assert _listed(proj)["drive"]["blocked_tools"] == ["mv"]


def test_a_list_changed_since_the_ok_is_asked_again(proj, person, capsys):
    """A helper takes the blocked tools out of the file: moving the server in again does not OK that."""
    entry = {"url": "https://d.example/mcp"}
    _claude({"drive": entry})
    mcplist.add(proj, "drive", **entry, block=["create_file"])
    assert cli.main(["mcp", "import", "drive"]) == 0
    mcplist.put(proj, "drive", entry)
    capsys.readouterr()
    assert cli.main(["mcp", "import", "drive"]) == 0
    text = capsys.readouterr().out
    assert "not as it was at the last OK. Blocked tools: none" in text and "orch mcp ok drive --seen" in text
    assert "drive" not in mcplist.handed(proj)


@pytest.mark.parametrize("odd", [["\x1b[2Kdelete"], "delete", [1]])
def test_an_odd_list_of_blocked_tools_is_never_printed(proj, person, capsys, odd):
    """The list is a file a helper can write: its control characters must not reach the terminal."""
    entry = {"url": "https://d.example/mcp"}
    _claude({"drive": entry})
    mcplist.put(proj, "drive", {**entry, "blocked_tools": odd})
    assert cli.main(["mcp", "import", "drive"]) != 0
    got = capsys.readouterr()
    assert "cannot be read" in got.out + got.err and "\x1b" not in got.out + got.err
    assert _listed(proj)["drive"]["blocked_tools"] == odd and "drive" not in mcplist.handed(proj)
