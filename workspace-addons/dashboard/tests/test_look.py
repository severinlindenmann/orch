import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from orch_dashboard import actions, look
from orch_dashboard.data import load_state

from .test_act import acts, calls, post

HERE = Path(__file__).parent
WEB = HERE.parent / "src" / "orch_dashboard" / "web"
BY = actions.actor()


def fake(tmp_path, show=None, profile=None, services=("relay",)):
    """A fake `orch`: look show / shared-pages / status / <service> profile print canned JSON; every call is logged."""
    d = tmp_path / "lookorch"
    d.mkdir()
    st = {
        "show": show
        or {
            "icon": "wallet",
            "color": "amber",
            "set_by": "human",
            "services": {s: {"icon": "wallet"} for s in services},
        },
        "shared": True,
        "profile": profile
        or {
            "name": "Pilatus relay",
            "description": "Bills and taxes",
            "tags": ["money"],
            "pending": {"description": "Bills, taxes and budget", "tags": ["money", "tax"]},
        },
        "status": [
            {
                "workspace": str(tmp_path / "Pilatus"),
                "name": "Pilatus",
                "icon": "wallet",
                "color": "amber",
                "addons": [{"addon": "dashboard", "url": "http://127.0.0.1:8421"}],
            },
            {
                "workspace": "/x/Home",
                "name": "Home",
                "icon": "house",
                "color": "teal",
                "addons": [{"addon": "dashboard", "url": "http://evil.example/"}],
            },
            {"workspace": "/x/Garden", "name": "Garden", "icon": None, "color": None, "addons": []},
        ],
    }
    (d / "state.json").write_text(json.dumps(st))
    s = d / "orch"
    s.write_text(f"""#!{sys.executable}
import json, pathlib, sys
d = pathlib.Path(__file__).parent
argv = sys.argv[1:]
with open(d / "calls.jsonl", "a") as f:
    f.write(json.dumps(argv) + "\\n")
st = json.loads((d / "state.json").read_text())
a = [x for x in argv if x not in ("--json", "--by") and not x.startswith("human:")]
if a[:2] == ["look", "show"]: print(json.dumps(st["show"]))
elif a[:2] == ["look", "shared-pages"]:
    if len(a) > 2: st["shared"] = a[2] == "on"; (d / "state.json").write_text(json.dumps(st))
    print(json.dumps({{"on": st["shared"]}}))
elif a[:2] == ["look", "link-previews"]: print(json.dumps({{"on": True}}))
elif a[:2] == ["look", "set"]: print(json.dumps({{"icon": "x", "color": "y"}}))
elif a[:1] == ["status"]: print(json.dumps(st["status"]))
elif len(a) > 1 and a[1] == "profile": print(json.dumps(st["profile"]))
else: sys.exit(2)
""")
    s.chmod(0o755)
    return s


def test_op_table_builds_the_look_commands():
    assert actions.build_argv("look.set", {"icon": "wallet", "color": "amber"}) == [
        "look",
        "set",
        "--icon=wallet",
        "--color=amber",
        "--by",
        BY,
        "--json",
    ]
    assert actions.build_argv("look.set", {"icon": None, "color": None})[:4] == [
        "look",
        "set",
        "--icon=none",
        "--color=auto",
    ]
    assert actions.build_argv("look.shared", {"on": False}) == [
        "look",
        "shared-pages",
        "off",
        "--by",
        BY,
        "--json",
    ]
    assert actions.build_argv("look.previews", {"on": True})[:3] == ["look", "link-previews", "on"]
    assert actions.build_argv(
        "look.profile", {"service": "relay", "description": " Bills ", "tags": ["a", "b-1"]}
    ) == [
        "relay",
        "profile",
        "--description=Bills",
        "--tags=a,b-1",
        "--by",
        BY,
        "--json",
    ]
    assert actions.build_argv("look.profile", {"service": "publish", "tags": []})[:3] == [
        "publish",
        "profile",
        "--tags=",
    ]


@pytest.mark.parametrize(
    "op,args",
    [
        ("look.set", {"icon": "../x", "color": "amber"}),
        ("look.set", {"icon": "wallet", "color": "Amber;rm"}),
        ("look.set", {"icon": 5}),
        ("look.set", {"icon": "wallet", "by": "agent:claude"}),  # a caller is never a request field
        ("look.shared", {"on": "yes"}),
        ("look.previews", {"on": "yes"}),
        ("look.previews", {}),
        ("look.shared", {"on": True, "by": "human:boss"}),
        ("look.profile", {"service": "ssh", "description": "x"}),
        ("look.profile", {"service": "relay", "description": "two\nlines"}),
        ("look.profile", {"service": "relay", "description": "x" * 281}),
        ("look.profile", {"service": "relay", "tags": "a"}),
        ("look.profile", {"service": "relay", "tags": ["a", "b", "c", "d", "e"]}),
        ("look.profile", {"service": "relay", "tags": ["Bad Tag"]}),
        ("look.profile", {"service": "relay"}),
        ("look.profile", {"service": "relay", "text": "x"}),
    ],
)
def test_bad_requests_are_refused(op, args):
    with pytest.raises(actions.BadRequest):
        actions.build_argv(op, args)


def test_load_look_reads_show_status_and_profile(tmp_path, ws):
    orch = fake(tmp_path)
    look.forget(ws)
    d = look.load_look(ws, str(orch), fresh=True)
    assert (d["icon"], d["color"], d["set_by"], d["shared_pages"], d["service"]) == (
        "wallet",
        "amber",
        "human",
        True,
        "relay",
    )
    assert d["description"] == "Bills and taxes" and d["pending"] == "Bills, taxes and budget"
    assert d["tags"] == ["money"] and d["pending_tags"] == ["money", "tax"] and d["waiting"] is True
    assert d["relay_name"] == "Pilatus relay"
    by_name = {w["name"]: w for w in d["workspaces"]}
    assert by_name["Pilatus"]["here"] is True and by_name["Pilatus"]["url"] == "http://127.0.0.1:8421"
    assert by_name["Home"]["url"] is None  # only a link to this computer is kept
    assert by_name["Garden"]["url"] is None and by_name["Garden"]["icon"] is None
    # E2E r12 #20: each row carries its folder, shown under the name in the switcher
    assert all(isinstance(w["folder"], str) and w["folder"] for w in d["workspaces"])


def test_load_look_without_a_service_has_no_description_target(tmp_path, ws):
    orch = fake(tmp_path, services=())
    d = look.load_look(ws, str(orch), fresh=True)
    assert d["service"] is None and d["description"] is None and d["pending"] is None


def test_no_look_without_the_command(ws):
    assert look.load_look(ws, None, fresh=True) is None


def test_state_carries_look_only_on_the_live_page(tmp_path, ws):
    orch = fake(tmp_path)
    assert load_state(ws, str(orch), with_settings=True, fresh=True)["look"]["icon"] == "wallet"
    assert load_state(ws, str(orch))["look"] is None  # a snapshot is shared: no look block


def test_ops_run_orch_and_the_cache_is_dropped(tmp_path, act_server, act_orch):
    code, text, _ = post(act_server, {"op": "look.set", "args": {"icon": "bank", "color": None}})
    assert code == 200, text
    assert [c for c in acts(act_orch) if c[0] == "look"][-1] == [
        "look",
        "set",
        "--icon=bank",
        "--color=auto",
        "--by",
        BY,
        "--json",
    ]
    code, text, _ = post(act_server, {"op": "look.set", "args": {"icon": "a b"}})
    assert code == 400


def test_profile_proposal_reaches_the_relay_without_a_proof(act_server, act_orch):
    code, text, _ = post(
        act_server,
        {"op": "look.profile", "args": {"service": "relay", "description": "Bills", "tags": ["money"]}},
    )
    assert code == 200, text
    assert [c for c in calls(act_orch) if c[:2] == ["relay", "profile"]][-1] == [
        "relay",
        "profile",
        "--description=Bills",
        "--tags=money",
        "--by",
        BY,
        "--json",
    ]
    code, text, _ = post(
        act_server, {"op": "workspace.set", "args": {"field": "description", "text": "Bills"}}
    )
    assert code == 200, text


def test_web_files_are_served_and_hooked(server):
    import urllib.request

    for name, marker in (
        ("look.js", "OrchLook"),
        ("switcher.js", "ws-switch"),
        ("places.js", "OrchPlaces"),
        ("look-icons.js", "OrchLookData"),
        ("kit/widgets.css", ".wsb:where"),
        ("look-colors.css", "data-c=teal"),
    ):
        assert marker in urllib.request.urlopen(f"{server}/{name}").read().decode(), name
    import re

    from orch_dashboard import server as srv_mod

    page = urllib.request.urlopen(f"{server}/").read().decode()
    # the page's scripts may come joined as bundles (ORCH-3569 step 4): each bundle stands for its files, in order
    refs = []
    for ref in re.findall(r'(?:src|href)="([^"?]+)', page):
        refs.extend(srv_mod.bundle_parts(ref) if srv_mod.BUNDLE_NAME.fullmatch(ref) else [ref])
    for tag in ("look-icons.js", "look.js", "places.js", "switcher.js", "kit/widgets.css", "look-colors.css"):
        assert tag in refs, tag
    assert refs.index("look.js") < refs.index("app.js")
    assert refs.index("places.js") < refs.index("switcher.js")


def test_place_id_is_a_hash_of_the_local_id_never_the_id(tmp_path):
    from orch.addons import put_local_id

    (tmp_path / ".orch").mkdir()
    assert look.place_id(tmp_path) is None  # a copy without a local id
    put_local_id(tmp_path, "a" * 32)
    pid = look.place_id(tmp_path)
    assert pid and pid.startswith("ws_") and len(pid) == 27 and "a" * 8 not in pid
    assert look.place_id(tmp_path) == pid  # stable


def test_generated_files_match_the_contract():
    gen = HERE.parent / "tools" / "gen_look_icons.py"
    if not (HERE.parents[2] / "contracts" / "look.json").exists():
        pytest.skip("contracts/ not in this checkout")
    assert subprocess.run([sys.executable, str(gen), "--check"], check=False).returncode == 0, (
        "run tools/gen_look_icons.py"
    )


def test_node_tests():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    r = subprocess.run(
        [node, "--test", str(HERE / "look.test.js")], capture_output=True, text=True, check=False
    )
    assert r.returncode == 0, r.stdout[-800:] + r.stderr[-400:]


def test_workspace_needs_are_local_and_cached(ws, tmp_path, monkeypatch):
    from orch_dashboard import data

    other = tmp_path / "Other"
    (other / ".orch").mkdir(parents=True)
    outside = tmp_path / "Outside"
    (outside / ".orch").mkdir(parents=True)
    seen = []

    def run(binary, args, root, timeout=5):
        if args[0] == "look":
            return {"icon": "house"}
        if args[0] == "status":
            return [{"workspace": str(p), "name": p.name} for p in (ws, other, tmp_path / "Missing")]
        assert args == ["needs", "--json"] and timeout == 3
        seen.append(root)
        return [{}, {}] if root == ws else None

    monkeypatch.setattr(data, "run_orch", run)
    look.forget(ws)
    shown = look.load_look(ws, "orch")
    rows = shown["workspaces"]
    assert [r["needs"] for r in rows] == [None, None, None]
    # this workspace is not asked again: the state counts its own needs list (ORCH-1621); a workspace that runs
    # nothing ("Not running") is not asked either: stays fast
    assert seen == []
    filled = data._with_own_needs(shown, {"home": {"count": 2, "screen": []}})
    assert [r["needs"] for r in filled["workspaces"]] == [2, None, None]
    assert [r["needs"] for r in shown["workspaces"]] == [None, None, None]  # the kept look is not changed
    look.load_look(ws, "orch")
    assert seen == []


def test_another_workspace_shows_the_number_of_its_own_home(ws, tmp_path, monkeypatch):
    """ORCH-5469: one question and one ticket in Review were "1 needs you" in the switcher and 2 on Home: the
    switcher counted the rows of `orch needs`, which leave Review out. Now the core's one count, for both."""
    from orch import counts

    from orch_dashboard import data

    other = tmp_path / "Other"
    (other / ".orch").mkdir(parents=True)
    tickets = [
        {"id": "t_asksaa", "status": "active", "questions": [{"id": "q1", "answer": None}]},
        {"id": "t_reviewa", "status": "review"},
    ]
    summary = counts.summary(tickets)
    running = [{"addon": "dashboard", "url": "http://127.0.0.1:8790/"}]

    def run(binary, args, root, timeout=5):
        if args[0] == "look":
            return {"icon": "house"}
        if args[0] == "status":
            return [{"workspace": str(p), "name": p.name, "addons": running} for p in (ws.resolve(), other)]
        assert (args, root) == (["counts", "--json"], other)
        return summary

    monkeypatch.setattr(data, "run_orch", run)
    look.forget(ws)
    shown = data._with_own_needs(look.load_look(ws, "orch"), data.load_counts(tickets, {}))
    assert [(w["here"], w["needs"]) for w in shown["workspaces"]] == [(True, 2), (False, 2)]
    assert look.home_needs(None) is None and look.home_needs({"needs_you": {"count": 1}}) is None
