"""Settings contracts shared with delegated shell handlers and the API lane."""

import pytest

from tests import webjs


def test_settings_navigation_and_cards():
    src = webjs.all_js()
    for text in (
        "'data-key':'settings-tab-' + id",  # layout M (ORCH-4149) with tabs like draft C (owner, q4): a tab per page
        "'data-action':'settings-rule'",
        "'data-key':'settings-switch-'",
        "a.dashboard?.panel === 'phone'",
        "panel('phone', phonePanel(phoneAddon, settings))",
        "'Connection'",
        "function addonDetailPage(addon)",
        "'Remove ' + label",  # D6: one list ends with Remove and what stays (no 'About this add-on')
        "OrchLook?.settingsSection('Shared pages')",  # W-059: on the sharing add-on's own Settings page
        "agent-card",
        "role:'status', className:'meta test-note'",
        "'data-action':'agent-test'",
        "'data-action':'settings-addon'",
        "settingsText('span', {className:'meta'}, r.line)",  # ORCH-4319: the add-on list row (settings-home.js)
        "panelOf(id) === 'repeats'",
        "isPublish(id)",
        "a?.dashboard?.label",
    ):
        assert text in src
    assert "className:'settings-details'" not in src
    assert "OrchMobileMode" not in src  # Mobile mode is gone (ORCH-2833)
    # the phone tab is a real tab that stays in Settings (no link away to the add-on page)
    assert "href:'#addon/' + phoneAddon.name" not in src
    # the add-on detail page has no Details toggle; phones are paired on the relay admin page, not here
    detail = src[src.index("function addonDetailPage(addon)") :][:3500]
    assert "h('summary'" not in detail and "'Details'" not in detail
    assert "Pair a phone" not in src and "phonePairDialog" not in src
    assert "history.pushState(null, '', '#settings/' + (SETTINGS_TAB_ADDRESS[tab] || tab))" in src
    assert "h('span', {className:'set-label'}, 'Folder')" in src
    # folder: plain name + Copy path + quiet full path, no Details toggle
    folder = src[src.index("h('span', {className:'set-label'}, 'Folder')") :][:900]
    assert "'Copy path'" in folder and "h('summary'" not in folder
    assert "agent:'Your helper'" in src and "'Agent'" not in src  # layout M: the page is Your helper
    css = (webjs.WEB / "pages/settings.css").read_text()
    assert "@media(max-width:760px)" in css
    assert "overflow-x:auto" in css
    assert "min-height:44px" in css


def test_switch_rows_choices_and_closed_details_owner_pass():
    look = (webjs.WEB / "look.js").read_text(encoding="utf-8")
    css = (webjs.WEB / "pages/settings.css").read_text(encoding="utf-8")
    # Shared pages: like every other switch row (no label line above, so nothing wraps at 390 px)
    row = look[look.index("'data-key': 'lk-shared-row'") :][:500]
    assert "set-label" not in row and "className: 'switch'" in row
    # "When": the unselected choice is outlined like the hours choice; full width when stacked
    assert ".settings .copies-choices .btn.ghost{border-color:var(--border-strong);color:var(--text)}" in css
    narrow = css[css.index("@media(max-width:720px)") :]
    stacked = ".settings .copies-choices{justify-self:stretch;flex-direction:column;align-items:stretch}"
    assert stacked in narrow
    assert ".settings .copies-details{padding:0 16px;" in css


def test_repeat_window_offers_plain_choices_and_open_tickets():
    src = webjs.all_js()
    assert (
        "const REPEAT_FREQ = [['daily', 'Every day'], ['weekly', 'Every week'], ['monthly', 'Every month'], ['custom', 'Custom']];"
        in src
    )
    assert "tickets().filter(t => only ? t.id === only : !['done', 'dropped'].includes(t.status))" in src
    assert "{addon:addonName || route().id, verb:'repeat', target, value:plan.phrase}" in src
    assert "verb:'copy', target:ticket.value" in src
    assert "if (route().kind === 'addon') await loadAddon(route().id)" in src


def test_shared_links_are_optional_and_use_plain_actions():
    src = webjs.all_js()
    for text in (
        "fetch('/api/links', {cache:'no-store'})",
        "if (res.status !== 200) { sharedLinks = null; sharedApps = null; sharedLinksDown = false; return; }",
        "Array.isArray(data.links)",
        "catch (_) { sharedLinks = null; sharedApps = null; sharedLinksDown = false; }",
        "if (!link.copy) return;",
        "window.UI.copyText(link.link)",
        "act('link.extend', {id:link.id, days})",
        "act('link.stop', {id:link.id})",
        "'The link stops working.'",
        "'Stop sharing', send",
        "bindAddonControls(host)",
        "'data-native':'link-share'",  # the page heading's "Share a file"
    ):
        assert text in src


def test_published_apps_copy_their_link_and_have_settings():
    """ORCH-2465: an app row's Copy link uses the link from /api/links (with its private key, never in the view);
    Settings offers restart or start, stop and delete (with a confirm) by the checked app name."""
    src = webjs.all_js()
    for text in (
        "sharedApps = Array.isArray(data.apps) ? data.apps : null;",
        "control.dataset.native.startsWith('app-') ? appAction(control)",
        "sharedApps?.find(a => a.name === control.dataset.appName)",
        "window.UI.copyText(app.link)",
        "act(op, {name:app.name})",
        "send('app.restart'",
        "send('app.stop'",
        "act('app.delete', {name:app.name})",
        "act('app.set', {name:app.name, ...what})",
        "act('app.set', {name:app.name, new_token:true})",
        "'The old link stops working. People need the new one.'",
        "'Delete app'",
    ):
        assert text in src


def test_message_button_opens_chat():
    src = webjs.all_js()
    part = src[src.index("function messageSend(") : src.index("async function copyText(")]
    assert "location.hash = '#chat/' + peer" in part
    assert "dialog(" not in part


def test_actions_and_feature_detection_in_node():
    import shutil
    import subprocess

    import pytest

    if not shutil.which("node"):
        pytest.skip("node not installed")
    script = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
vm.runInThisContext(source);
const controls = [], calls = [];
function node(tag, attrs = {}) {
  const n = {tag, ...attrs, children:[], options:[], value:'', dataset:{},
    append(...kids) { this.children.push(...kids.filter(Boolean)); if (tag === 'select') { this.options.push(...kids); if (!this.value) this.value = kids[0]?.value || ''; } },
    setAttribute() {}, focus() {}};
  return n;
}
const selects = [];
global.h = (tag, attrs, ...kids) => { const n = node(tag, attrs); n.append(...kids); if (tag === 'select') selects.push(n); return n; };
global.el = tag => node(tag);
global.button = (text, cls, fn) => { const n = node('button', {text, onclick:fn}); controls.push(n); return n; };
global.Option = function(text, value) { return {text, value}; };
global.dialog = () => ({d:node('dialog'), actions:node('div')});
global.snapshot = false;
global.capitalise = s => s[0].toUpperCase() + s.slice(1);
global.tickets = () => [{id:'t_open', title:'Open', status:'ready'}, {id:'t_done', status:'done'}, {id:'t_drop', status:'dropped'}];
global.route = () => ({kind:'addon', id:'automation'});
global.window = {orch:{open() {}, close:async () => {}, toast() {}}};
global.act = async (op, args) => { calls.push({op, args}); return {ok:true}; };
loadAddon = async () => {};
(async () => {
  const plan = repeatPlan;
  assert.deepEqual(plan({freq:'daily', time:'07:30'}), {phrase:'daily 07:30', summary:'Repeats every day at 07:30', hint:''});
  assert.equal(plan({freq:'weekly', days:[1], time:'08:00'}).phrase, 'every monday 08:00');
  assert.equal(plan({freq:'weekly', days:[1], time:'08:00'}).summary, 'Repeats every Monday at 08:00');
  assert.equal(plan({freq:'weekly', days:[5, 1, 3], time:'08:05'}).phrase, '5 8 * * 1,3,5');
  assert.equal(plan({freq:'weekly', days:[5, 1, 3], time:'08:05'}).summary, 'Repeats every Monday, Wednesday and Friday at 08:05');
  assert.equal(plan({freq:'weekly', days:[0], time:'09:00'}).phrase, 'every sunday 09:00');
  assert.equal(plan({freq:'weekly', days:[], time:'08:00'}).phrase, null);
  assert.equal(plan({freq:'monthly', monthday:15, time:'09:00'}).phrase, 'monthly 15 09:00');
  assert.equal(plan({freq:'monthly', monthday:31, time:'09:00'}).phrase, 'monthly 31 09:00');
  assert.equal(plan({freq:'monthly', monthday:32, time:'09:00'}).phrase, null);
  assert.equal(plan({freq:'custom', every:3, time:'06:10'}).phrase, '10 6 */3 * *');
  assert.equal(plan({freq:'custom', every:1, time:'06:10'}).phrase, 'daily 06:10');
  assert.equal(plan({freq:'custom', every:0, time:'06:10'}).phrase, null);
  // owner feedback 14 Nov (fb20): custom = every N minutes (5 or more) or hours, no time of day
  assert.deepEqual(plan({freq:'custom', unit:'minutes', every:5, time:''}), {phrase:'every 5 minutes', summary:'Repeats every 5 minutes', hint:''});
  assert.equal(plan({freq:'custom', unit:'minutes', every:4}).phrase, null);
  assert.equal(plan({freq:'custom', unit:'minutes', every:60}).phrase, null);
  assert.equal(plan({freq:'custom', unit:'hours', every:2}).phrase, 'every 2 hours');
  assert.equal(plan({freq:'custom', unit:'hours', every:1}).summary, 'Repeats every 1 hour');
  assert.equal(plan({freq:'custom', unit:'hours', every:24}).phrase, null);
  assert.deepEqual(cronToChoice('*/10 * * * *'), {freq:'custom', days:[1], monthday:1, time:'08:00', unit:'minutes', every:10});
  assert.equal(cronToChoice('0 */3 * * *').unit, 'hours');
  assert.equal(cronToChoice('*/2 * * * *'), null);
  assert.equal(cronToChoice('0 8 */3 * *').unit, 'days');
  assert.equal(cronWords('*/2 * * * *'), 'every 2 minutes');
  assert.equal(cronWords('5 4 * * 1,3'), 'a custom plan');
  assert.equal(plan({freq:'daily', time:''}).phrase, null);
  assert.equal(plan({freq:'daily', time:'25:00'}).phrase, null);
  global.location = {hash:''};
  messageSend({dataset:{sendTo:'ws_abcdefghij'}});
  assert.equal(location.hash, '#chat/ws_abcdefghij');
  messageSend({dataset:{sendTo:'../../bad'}});
  assert.equal(location.hash, '#chat/ws_abcdefghij');
  global.fetch = async () => ({status:200, json:async () => ({links:[]})});
  await loadSharedLinks(); assert.deepEqual(sharedLinks, []);
  global.fetch = async () => ({status:200, json:async () => ({links:[], unreachable:true})});
  await loadSharedLinks(); assert.equal(sharedLinksDown, true); assert.deepEqual(sharedLinks, []);
  global.fetch = async () => ({status:404});
  await loadSharedLinks(); assert.equal(sharedLinks, null); assert.equal(sharedLinksDown, false);
  global.fetch = async () => { throw new Error('offline'); };
  await loadSharedLinks(); assert.equal(sharedLinks, null);
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
    subprocess.run(
        ["node", "-e", script, str(webjs.WEB / "pages/settings.js")],
        check=True,
        capture_output=True,
        text=True,
    )


def test_load_addons_passes_only_known_panels():
    from orch_dashboard.data import load_addons

    def row(name, panel):
        return {"name": name, "active": True, "dashboard": {"label": "X", "icon": "link", "panel": panel}}

    rows = load_addons(
        None, None, [row("aaa", "links"), row("bbb", "<script>"), row("ccc", None), row("ddd", "browser")]
    )
    got = {r["name"]: r["dashboard"]["panel"] for r in rows}
    assert got == {
        "aaa": "links",
        "bbb": None,
        "ccc": None,
        "ddd": "browser",
    }  # browser: the Browser page, ORCH-1494


def test_load_addons_passes_place_settings_and_defaults_to_nav():
    from orch_dashboard.data import load_addons

    def row(name, **extra):
        return {"name": name, "active": True, "dashboard": {"label": "X", "icon": "link", **extra}}

    rows = load_addons(None, None, [row("aaa", place="settings"), row("bbb"), row("ccc", place="<x>")])
    assert {r["name"]: r["dashboard"]["place"] for r in rows} == {
        "aaa": "settings",
        "bbb": "nav",
        "ccc": "nav",
    }


def test_load_addons_keeps_the_live_session_page_flag():
    """ORCH-15: the ticket's Live session card finds Focus by [page] live_session; dropping the flag here hid
    "Watch live" in the real dashboard and left only "Copy command"."""
    from orch_dashboard.data import load_addons

    def row(name, page):
        return {"name": name, "active": True, "dashboard": {"label": "X", "icon": "link"}, "page": page}

    rows = load_addons(
        None,
        None,
        [
            row("focus", {"path": "/", "label": "Open Focus", "live_session": True}),
            row("other", {"path": "/", "label": "Open"}),
            row("odd", {"path": "/", "live_session": "yes"}),
        ],
    )
    pages = {r["name"]: r["page"] for r in rows}
    assert pages["focus"] == {"path": "/", "label": "Open Focus", "live_session": True}
    assert pages["other"] == {"path": "/", "label": "Open"}
    assert pages["odd"] == {"path": "/", "label": ""}


def test_settings_git_private(ws, monkeypatch):
    from orch_dashboard import data

    default = {"count": 0, "lines": [], "agent_command_ignored": False, "pending": []}
    assert data.load_settings(ws, None)["git_private"] == default
    replies = [None, [], {}, {"count": "3", "lines": "bad", "agent_command_ignored": "yes"}]
    replies.append(
        {
            "count": 3,
            "lines": [None, "x" * 350, 1, "two", "three", "ignored", "five"],
            "agent_command_ignored": True,
        }
    )
    for reply in replies:
        calls = []

        def run(binary, args, root, calls=calls, reply=reply):
            calls.append((binary, args, root))
            return reply if args == ["private", "--json"] else None

        monkeypatch.setattr(data, "run_orch", run)
        result = data.load_settings(ws, "orch")["git_private"]
        assert ("orch", ["private", "--json"], ws) in calls
        assert result == (
            default
            if reply is not replies[-1]
            else {
                "count": 3,
                "lines": ["x" * 300, "two", "three", "ignored"],
                "agent_command_ignored": True,
                "pending": [],
            }
        )


def test_settings_pull_requests_only_with_github_remote_or_addon(ws, monkeypatch):
    """ORCH-971: the two pull-request switches need a github.com remote or the pull-requests add-on on."""
    from orch_dashboard import data

    assert data.load_settings(ws, None)["pull_requests"] is False
    rows = [{"name": "pull-requests", "active": False}]
    monkeypatch.setattr(data, "run_orch", lambda b, args, r: rows if args[:2] == ["addon", "list"] else None)
    assert data.load_settings(ws, "orch")["pull_requests"] is False
    rows[0]["active"] = True
    assert data.load_settings(ws, "orch")["pull_requests"] is True
    rows[0]["active"] = False
    (ws / ".git").mkdir(exist_ok=True)
    (ws / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = git@github.com:me/repo.git\n', encoding="utf-8"
    )
    assert data.load_settings(ws, "orch")["pull_requests"] is True


def test_settings_merge_queue_only_with_the_addon_on_and_never_a_value_the_queue_ignores(ws, monkeypatch):
    """ORCH-5019: the Merge queue card shows what the queue really uses; nothing while its add-on is off."""
    from orch_dashboard import data

    assert data.load_settings(ws, None)["merge_queue_choices"] is None
    rows = [{"name": "pull-requests", "active": False}]
    monkeypatch.setattr(data, "run_orch", lambda b, args, r: rows if args[:2] == ["addon", "list"] else None)
    assert data.load_settings(ws, "orch")["merge_queue_choices"] is None
    rows[0]["active"] = True
    assert data.load_settings(ws, "orch")["merge_queue_choices"] == {
        "max_group": 5,
        "group_check": "github",
        "bases": ["develop"],
    }
    cfg = ws / ".orch" / "config.toml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(
        '[pull_requests]\nmax_group = 12\ngroup_check = "Local"\nbases = ["develop", "main", "next"]\n',
        encoding="utf-8",
    )
    assert data.load_settings(ws, "orch")["merge_queue_choices"] == {
        "max_group": 12,
        "group_check": "local",
        "bases": ["develop", "next"],
    }
    # outside the choices = the default, exactly as the add-on reads it (its settings.py)
    cfg.write_text(
        '[pull_requests]\nmax_group = 99\ngroup_check = "cloud"\nbases = "develop"\n', encoding="utf-8"
    )
    assert data.load_settings(ws, "orch")["merge_queue_choices"] == {
        "max_group": 5,
        "group_check": "github",
        "bases": ["develop"],
    }
    cfg.write_text("[pull_requests\n", encoding="utf-8")  # a broken file: the defaults, no error
    assert data.load_settings(ws, "orch")["merge_queue_choices"]["max_group"] == 5


def test_the_merge_queue_and_usage_choices_become_the_addons_own_act_commands():
    """ORCH-5019: the three clicks are the generic addon.act, the value always after `--`."""
    from orch_dashboard import actions

    for addon, verb, target in (
        ("pull-requests", "group-size", "12"),
        ("pull-requests", "group-check", "local"),
        ("usage", "route", "start"),
    ):
        argv = actions.build_argv("addon.act", {"addon": addon, "verb": verb, "target": target})
        assert argv[:3] == [addon, "act", verb] and argv[-2:] == ["--", target]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("addon.act", {"addon": "pull-requests", "verb": "group-size", "target": "-5"})


def test_settings_pending_carries_every_hashed_field_in_full(ws, monkeypatch):
    from orch_dashboard import data

    row = {
        "name": "mine",
        "key": "a" * 64,
        "showable": True,
        "adapter": "generic",
        "command": "c" * 450,
        "interactive": "live",
        "prompt": "stdin",
    }
    bad = {"name": "Bad Name", "key": "a" * 64, "command": "x"}
    monkeypatch.setattr(
        data,
        "run_orch",
        lambda b, a, r: (
            {"count": 0, "lines": [], "pending_agents": [row, bad]} if a == ["private", "--json"] else None
        ),
    )
    assert data.load_settings(ws, "orch")["git_private"]["pending"] == [row]


def test_settings_agents_carry_their_install_page(ws, monkeypatch):
    """ORCH-4899: the How to install link of a helper tool that is not found needs `install_url` on the page."""
    from orch_dashboard import data

    url = "https://tool.example/install"
    row = {"name": "tool", "label": "Tool", "found": False, "status": "not found", "install_url": url}
    monkeypatch.setattr(data, "run_orch", lambda b, a, r: [row] if a == ["agents", "--json"] else None)
    assert [(a["name"], a["install_url"]) for a in data.load_settings(ws, "orch")["agents"]] == [
        ("tool", url)
    ]


def test_settings_splits_installed_and_available(ws, monkeypatch):
    """`installed: false` rows (shipped, not installed) go to settings.available; a missing key still means installed."""
    from orch_dashboard import data

    rows = [
        {"name": "old", "description": "Old mock row", "active": True},  # no `installed` key = installed
        {"name": "alpha", "installed": True, "active": False, "description": "A"},
        {
            "name": "factory",
            "installed": False,
            "active": False,
            "version": "0.1.0",
            "description": "Shows the plan.",
            "background": True,
            "recommended": True,
            "dashboard": {"label": "Factory", "icon": "link", "order": 5, "panel": None},
        },
        {"name": "Bad Name", "installed": False},
        "junk",
    ]

    def run(binary, args, root):
        return rows if args == ["addon", "list", "--catalog", "--json"] else None

    monkeypatch.setattr(data, "run_orch", run)
    out = data.load_settings(ws, "orch")
    assert [a["name"] for a in out["addons"]] == ["old", "alpha"]
    assert len(out["available"]) == 1
    f = out["available"][0]
    assert (f["name"], f["label"], f["recommended"], f["background"]) == ("factory", "Factory", True, True)
    assert f["description"] == "Shows the plan." and "Adds a dashboard tab: Factory" in f["consent"]
    # ORCH-3903: the All add-ons page draws each row with its menu icon; none (or an odd name) is ""
    assert f["icon"] == "link" and [a["icon"] for a in out["addons"]] == ["", ""]


def test_settings_row_icon_is_a_plain_name():
    """The icon name goes to the page as a kit icon name only: no markup, no odd characters."""
    from orch_dashboard import data

    assert data._icon({"dashboard": {"icon": "bolt"}}) == "bolt"
    assert data._icon({"icon": "share"}) == "share"
    assert data._icon({"dashboard": {"icon": "<svg onload=x>"}}) == ""
    assert data._icon({"dashboard": "x", "icon": 3}) == ""


def test_settings_rows_say_what_can_be_removed_and_the_label_is_never_lower_case(ws, monkeypatch):
    """core refuses `orch addon uninstall` for relay/publish: the row says removable false; a label never falls back to the package name."""
    from orch_dashboard import data

    rows = [
        {"name": "relay", "installed": True, "active": False, "description": "R"},
        {"name": "factory", "installed": True, "active": False, "description": "F"},
        {"name": "insights", "installed": False, "active": False, "description": "I"},
    ]
    monkeypatch.setattr(
        data,
        "run_orch",
        lambda b, args, root: rows if args == ["addon", "list", "--catalog", "--json"] else None,
    )
    out = data.load_settings(ws, "orch")
    assert {a["name"]: a["removable"] for a in out["addons"]} == {"relay": False, "factory": True}
    assert out["available"][0]["label"] == "Insights"


def test_a_fresh_state_read_forgets_the_cached_add_on_list():
    """The catalogue opens with /api/state?fresh=1: an add-on removed in the terminal must not wait for the 10 s cache."""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "src/orch_dashboard/server.py").read_text(encoding="utf-8")
    block = src[src.index("if fresh:") :][:200]
    assert "forget_static()" in block


def test_catalogue_dialog_adds_several_in_one_run_and_never_sends_again():
    """ORCH-1739: the catalogue is a pick list; the picks go in ONE addon.add, the row switch keeps addon.set."""
    src = webjs.all_js()
    start = src.index("// --- the page ---")
    body = src[start : src.index("function addonJobBanner", start)]
    assert "'Every add-on that comes with orch is already here and turned on.'" in body
    assert (
        "state?.settings || {}" in src and "st.available" in src
    )  # not installed yet, plus installed and off
    assert "op:'addon.add', args:{names}" in src
    assert "act('addon.set', {name, on}, {check:false})" in src[src.index("async function addonSet(") :][:400]
    assert "'settings-addon'" in src  # the row switch of an installed add-on (addon.set), unchanged
    assert "innerHTML" not in src[src.index("// --- the page ---") : src.index("function addonJobBanner")]


def test_the_publish_tab_shows_before_it_is_connected(tmp_path, monkeypatch):
    """ORCH-2170 (RP2): the Publish page is where a person connects it (paste box), so its tab is there as soon as
    the add-on is on, connected or not, and a failing publish server never hides it (ORCH-601)."""
    from orch_dashboard import data

    rows = [
        {
            "name": "publish",
            "active": True,
            "dashboard": {"label": "Publish", "icon": "link", "panel": "links"},
        }
    ]
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: None)  # the server and the CLI both fail
    out = data.load_addons(tmp_path, "orch", rows)
    assert out[0]["dashboard"]["panel"] == "links"
    assert not hasattr(data, "hide_unset_sharing")


def test_there_is_no_focus_preview_switch_any_more(ws, monkeypatch):
    """ORCH-816: the new Focus is the only Focus: no action, no settings op, no state field for the old switch."""
    from orch_dashboard import actions, data, server

    with pytest.raises(actions.BadRequest):
        actions.build_argv("focus_preview.set", {"on": True})
    assert "focus_preview.set" not in server.SETTINGS_OPS
    monkeypatch.setattr(data, "run_orch", lambda b, args, root: [] if args[:2] == ["addon", "list"] else None)
    (ws / ".orch" / "config.toml").write_text("[focus]\npreview = true\n")  # an old file reads without error
    assert "focus_preview_on" not in data.load_settings(ws, "orch")


def test_typing_on_is_a_plain_setting_the_dashboard_can_switch(ws, monkeypatch):
    """885: the refusal names a real switch (Settings > Add-ons > Focus); the op is `orch config set focus.session_typing`."""
    from orch_dashboard import actions, data, server

    assert actions.build_argv("typing.set", {"on": True})[:4] == [
        "config",
        "set",
        "focus.session_typing",
        "on",
    ]
    assert actions.build_argv("typing.set", {"on": False})[3] == "off"
    with pytest.raises(actions.BadRequest):
        actions.build_argv("typing.set", {"on": "yes"})
    assert "Let me type into the helper's screen" in server.TYPING_OFF and "Add-ons" in server.TYPING_OFF
    monkeypatch.setattr(data, "run_orch", lambda b, args, root: [] if args[:2] == ["addon", "list"] else None)
    assert data.load_settings(ws, "orch")["typing_on"] is True  # on by default (ORCH-2314)


def test_the_plain_terminal_switch_is_its_own_setting(ws, monkeypatch):
    """ORCH-261 (owner): typing into the plain terminal (a shell) is `orch config set focus.terminal_typing`, off."""
    from orch_dashboard import actions, data, server

    assert actions.build_argv("terminal-typing.set", {"on": True})[:4] == [
        "config",
        "set",
        "focus.terminal_typing",
        "on",
    ]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("terminal-typing.set", {"on": 1})
    assert "Let me type into the plain terminal" in server.TERMINAL_OFF and "is off" in server.TERMINAL_OFF
    assert "Settings \u2192 People" in server.TERMINAL_OFF  # ORCH-1684: the owner's switch is in People
    monkeypatch.setattr(data, "run_orch", lambda b, args, root: [] if args[:2] == ["addon", "list"] else None)
    assert data.load_settings(ws, "orch")["terminal_typing_on"] is False
    # ORCH-1656: answered at once with the Settings values read again, like every switch on that page; a full build
    # took seconds on a big workspace and the switch kept its old state, so a second click undid the first
    switches = [
        op for op in actions.OPS if op.endswith(".set") and op.split(".")[0] in ("typing", "terminal-typing")
    ]
    assert switches and all(op in server.SETTINGS_OPS for op in switches)


def test_only_the_owner_turns_the_plain_terminal_switch(ws):
    """ORCH-1684: a plain terminal is a shell with the owner's logins and keys: a token-login browser (never the owner)
    cannot turn its typing on or off; nothing runs."""
    from orch_dashboard import actions

    actions.REQUEST_PERSON.set("Lea")
    try:
        with pytest.raises(actions.NeedsPerson, match="Only the owner"):
            actions.run_op(ws, "orch-does-not-exist", "terminal-typing.set", {"on": True}, session=True)
    finally:
        actions.REQUEST_PERSON.set(None)
