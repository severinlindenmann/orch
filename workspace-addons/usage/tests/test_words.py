"""Small words found in the clean e2e of Usage (ORCH-931): ordinals, help lines, plain refusals, the On/Off label."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import jrun

from orch_usage import share
from orch_usage.cli import main


@pytest.mark.parametrize(
    "n,word",
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (111, "111th"),
    ],
)
def test_ordinal(n, word):
    assert share.ordinal(n) == word


def test_save_preset_says_every_2nd(cli, no_switcher):
    code, d = jrun(cli, "share", "--preset", "save")
    text = " ".join(d["counts"])
    assert code == 0 and "every 2nd Code start" in text and "2th" not in text


def test_help_has_one_line_per_command(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    for cmd in (
        "list",
        "needs",
        "seen",
        "history",
        "limit",
        "period",
        "order",
        "on",
        "off",
        "end",
        "share",
        "switching",
        "run",
        "start",
        "stop",
        "status",
    ):
        assert re.search(rf"^\s+{cmd}\s+\S", out, re.MULTILINE), cmd
    assert "SUPPRESS" not in out and "{list," not in out


@pytest.mark.parametrize(
    "argv,words",
    [
        (
            ["seen", "nonsense"],
            '"nonsense" is not a warning here. Use one of: all-at-limit, switch-failed, runs-out.',
        ),
        (["frob"], '"frob" is not an orch usage command. Run orch usage --help.'),
        (["limit"], "missing account, value"),
    ],
)
def test_wrong_words_are_refused_plainly(ws, capsys, argv, words):
    with pytest.raises(SystemExit) as e:
        main(argv)
    err = capsys.readouterr().err
    assert e.value.code == 2 and words in err and err.startswith("Refused:")
    assert "invalid choice" not in err and "error:" not in err


def test_the_on_label_follows_the_switch():
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    assert "text: 'On'}), on)" not in js  # never a fixed On next to the switch
    # ORCH-83: the switch alone says it (its name for a reader); a change waits for Save, so no word could follow it
    assert (
        "className: 'switch', type: 'checkbox', checked: c.on || null, 'aria-label': 'Use ' + a.label" in js
    )


def test_today_says_the_same_word_as_the_account():
    """ORCH-1468: TEAMCO said 'Over its limit' under Subscriptions and 'Skipped' under Today: one word per account.
    ORCH-4397: Started today replaced the Today tiles; it names each account by its label and colour only, so the
    account's word stays on its own tile (a subscription at its stop: 'At its stop', the word Settings uses)."""
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    at = js.index("  function startedToday(sp) {")
    started = js[at : js.index("\n  }\n", at)]
    assert "STATE[" not in started and "acc-chip" in started
    assert "text = 'At its stop'" in js
    assert "h('span', {className: 'pill', text: 'Skipped'})" not in js


def test_accounts_come_first_and_the_spread_says_it_is_not_applied_yet():
    """W-053 (owner 28 Nov): the page opens with the accounts and their use; 'How work is spread' sits below them
    and says plainly that a helper start does not use it yet (it is never hidden). ORCH-83 (owner picked draft C):
    the overview has the account tiles first, then Kinds of work, History and the spread side by side, then Today."""
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    view = js[js.index("  function overview(m) {") :]
    order = [
        view.index("group('Subscriptions'"),
        view.index("group('API credits'"),
        view.index("group('Model gateways'"),
        view.index("under.push(history("),
        view.index("under.push(spreadCard(m.share))"),
        view.index("parts.push(startedToday(m.spread))"),
    ]
    assert order == sorted(order)
    assert "if (m.share) under.push(spreadCard(m.share));" in view  # still drawn whenever the page has it
    assert (
        "'Not applied to helper starts yet. Your choice is saved; until then helpers use the accounts in their order.'"
        in js
    )
    assert "helpers do not follow it yet" not in js


def test_change_rules_sends_every_change_with_one_save():
    """ORCH-83 (owner picked draft C, 6 Dec): a change only marks its field; one Save sends all of them to the page's
    rules item (batch.py), keeps the ones not saved, warns before the page is left and never redraws over them."""
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    assert "type: 'orch.save', target: model.rules_save.item, revision: editRev" in js
    assert "text: JSON.stringify({changes: list.map(c => [c.verb, c.target])})" in js
    assert (
        "const missed = refused ? list[refused.index]" in js
        and "'Saved ' + saved + ' of ' + of + '. Not saved: '" in js
    )
    assert (
        "pruneEdits();\n    const left = computeChanges().list;" in js
    )  # an older dashboard: reload and compare
    assert "'Usage changed since you opened it. Reload; your changes are kept.'" in js
    assert "addEventListener('beforeunload'" in js
    assert "if (!busy && !saving && !editing && !document.hidden" in js  # the 30 s look skips Change rules
    assert "moves.sort((x, y) => x.place - y.place);" in js  # absolute places, smallest first
    # what stays its own click: Switch by itself, add, remove, check, a warning's button
    for words in (
        "act('switching'",
        "act('remove'",
        "act('check'",
        "act('restore'",
        "act('add'",
        "act('seen'",
        "act('switcher'",
    ):
        assert words in js


def test_a_saved_left_or_reset_end_is_never_sent_again():
    """Codex review of ORCH-83: "Left now" and "at its next reset" never read back as typed (the balance counts down,
    the reset becomes a date). After a Save the ones the dashboard counts as saved are dropped, so a second Save does
    not start the balance's count again (that would give back what was spent). An explicit $0 a day stays $0."""
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    assert "drop: [id, 'left'], value: v" in js and "drop: [id, 'end']" in js
    assert "dropSaved(list, refused ? refused.index : Number.isInteger(a.saved) ? a.saved : null);" in js
    assert js.index("dropSaved(list, refused") < js.index(
        "pruneEdits();\n    const left = computeChanges().list;"
    )
    assert "o.end === 'reset' ? !!a.ends_local" in js  # an older dashboard: an end is set now
    assert "d = money ? (c.day_dollars ?? 10) : 0;" in js and "c.day_dollars || 10" not in js


def _limit_pairs(bl, cl):
    """Run the page's own limitPairs() in node on two lists of limits; the periods of each pair."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    start = js.index("  function limitPairs(")
    body = js[start : js.index("\n  function accChanges(", start)]
    code = body + "\nconst a = JSON.parse(process.argv[1]), b = JSON.parse(process.argv[2]);\n"
    code += (
        "console.log(JSON.stringify(limitPairs(a, b).map(([x, y, i]) => [x && x.period, y && y.period, i])));"
    )
    out = subprocess.run(
        [node, "-e", code, json.dumps(bl), json.dumps(cl)], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


def test_limits_are_compared_by_period_not_place():
    """Codex review of ORCH-83: the server keeps limits sorted by period. A 5-hour limit added next to a weekly one
    comes back first after the Save: it must pair with itself (no change left), never show as two period swaps."""
    week, five = {"period": "week", "value": "90"}, {"period": "5h", "value": "95"}
    assert _limit_pairs([five, week], [week, five]) == [["week", "week", 0], ["5h", "5h", 1]]
    assert _limit_pairs([week], [week, five]) == [["week", "week", 0], [None, "5h", 1]]  # added
    assert _limit_pairs([week], [five]) == [["week", "5h", 0]]  # its period changed in the form
    assert _limit_pairs([five, week], [week]) == [["week", "week", 0], ["5h", None, -1]]  # removed


def test_the_page_opens_with_the_status_line_and_no_unread_pills():
    """ORCH-3740 (UX audit 10 Dec): the page opens with one plain status line; no 'Nothing to do for you' card, no
    switcher sentence under the title, no 'use not read yet' pill, and kinds of account with nothing in them are only
    Add buttons at the end of the page."""
    js = (Path(__file__).resolve().parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    view = js[js.index("  function overview(m) {") :]
    assert view.index("parts.push(statusLine(m.status))") < view.index("group('Subscriptions'")
    assert "Nothing to do for you" not in js
    assert "Switching needs the account switcher on this computer" not in js
    assert "r.state === 'unknown' ? null" in js
    assert view.index("parts.push(startedToday(m.spread))") < view.index("group('Add an account'")


def test_no_account_yet_is_one_card_with_one_next_step():
    """ORCH-4802: no account: one card, one filled button, and no controls over accounts that are not there."""
    from pathlib import Path

    js = (Path(__file__).parents[1] / "src/orch_usage/web/usage.js").read_text(encoding="utf-8")
    assert "Add the account your helpers use" in js
    assert "a.button.className = i ? 'btn ghost sm' : 'btn primary sm'" in js
    assert "edit.hidden = editing || noAccount(m);" in js
    assert "$('auto-row').hidden = elsewhere || noAccount(m);" in js
    body = js[js.index("    if (none) {") : js.index("    if (m.accounts.length && m.one_account")]
    assert "history(" not in body and "spreadCard" not in body
