"""ORCH-4919: small slips found in a walk through the Usage page and `orch usage`: the forecast's sentence, history rows
that said a thing twice, commands without a Next line, a stop reached without a time."""

import pytest
from conftest import jrun, switcher_data

from orch_usage import cli as usage_cli
from orch_usage import forecast, page, store, switching


def _kinds(words, *names):
    return {"kinds": [{"kind": n.lower(), "word": n, "words": words} for n in names]}


@pytest.mark.parametrize(
    "was,now,one,two",
    [
        (
            "lasts more than 7 days",
            "lasts until Mon 02:12",
            "Lead lasts until Mon 02:12 instead of lasting more than 7 days.",
            "Lead and Code last until Mon 02:12 instead of lasting more than 7 days.",
        ),
        (
            "lasts until Mon 02:12",
            "lasts more than 7 days",
            "Lead lasts more than 7 days instead of lasting until Mon 02:12.",
            "Lead and Code last more than 7 days instead of lasting until Mon 02:12.",
        ),
        (
            "lasts until Tue 21:00",
            "waits until Mon 14:00",
            "Lead waits until Mon 14:00 instead of lasting until Tue 21:00.",
            "Lead and Code wait until Mon 14:00 instead of lasting until Tue 21:00.",
        ),
        (
            "waits until Tue 21:00",
            "waits until Mon 14:00",
            "Lead waits until Mon 14:00 instead of Tue 21:00.",
            "Lead and Code wait until Mon 14:00 instead of Tue 21:00.",
        ),
        (
            "not used today",
            "waits: no room left",
            "Lead waits with no room left instead of not being used today.",
            "Lead and Code wait with no room left instead of not being used today.",
        ),
        (
            "waits: no room left",
            "not used today",
            "Lead is not used today instead of waiting with no room left.",
            "Lead and Code are not used today instead of waiting with no room left.",
        ),
        (
            "use not read yet",
            "lasts until Mon 02:12",
            "Lead lasts until Mon 02:12.",
            "Lead and Code last until Mon 02:12.",
        ),
        (
            "lasts until Mon 02:12",
            "use not read yet",
            "How long Lead lasts is not known yet.",
            "How long Lead and Code last is not known yet.",
        ),
    ],
)
def test_the_forecast_sentence_is_right_in_both_halves(was, now, one, two):
    assert forecast.change_lines(_kinds(was, "Lead"), _kinds(now, "Lead")) == [one]
    assert forecast.change_lines(_kinds(was, "Lead", "Code"), _kinds(now, "Lead", "Code")) == [two]


def _texts(cli, ws):
    """The page's rows and the same rows of `orch usage history`."""
    return [r["text"] for r in page.history_rows(ws)], cli("history")[1]


def test_a_switch_names_the_new_account_once(cli, fake_switcher, ws):
    jrun(cli, "list")
    jrun(cli, "switching", "on", "--by", "human:owner")
    ch = switching.choose(store.load(ws)["accounts"], usage_cli.cswap.read(), {}, 0.0)
    a = ch.target.account
    row = switching._row(f"switched to {a['label']}", a, "x", a["label"], ch.why, usage_cli._now())
    store._append_history(ws, [row])
    on_page, printed = _texts(cli, ws)
    assert on_page[0].count(a["label"]) == 1 and on_page[0].startswith("Switched to ")
    assert printed.splitlines()[0].count(a["label"]) == 1


def test_every_account_full_is_one_fact_about_no_single_account(cli, fake_switcher, ws):
    jrun(cli, "list")
    data = switcher_data()
    for a in data["accounts"]:
        a["usage"]["fiveHour"]["pct"] = 100
    fake_switcher.answer(data)
    switching.look(ws)
    on_page, printed = _texts(cli, ws)
    assert "Warning: every account is full or near its stop" in on_page
    line = next(x for x in printed.splitlines() if "every account" in x)
    assert line.count("every account") == 1 and "  Warning: every account" in line


def test_switching_without_a_word_says_how_it_is_set(cli, fake_switcher, ws):
    before = store.history(ws)
    code, out, _ = cli("switching")
    assert code == 0 and out.startswith("Switching is off") and "orch usage switching on" in out
    jrun(cli, "switching", "on", "--by", "human:owner")
    code, d = jrun(cli, "switching")
    assert code == 0 and d["switching"] is True and d["changed"] is False
    assert len(store.history(ws)) == len(before) + 1  # reading it back changed nothing


@pytest.mark.parametrize(
    "words", [("history",), ("route",), ("needs",), ("ask", "helpers"), ("stops",), ("only-keys",)]
)
def test_these_commands_end_with_the_next_step(cli, fake_switcher, ws, words):
    jrun(cli, "list")
    _, out, _ = cli(*words)
    assert out.strip().splitlines()[-1].startswith("Next: "), out


def test_stops_prints_whole_percents(cli, fake_switcher, ws):
    assert usage_cli._used_words(42.0) == "42% used" and usage_cli._used_words(42.7) == "42% used"
    assert usage_cli._used_words(99.6) == "99% used"  # not full yet
    assert usage_cli._used_words(None) == "not read yet"


def test_a_stop_reached_says_until_when(cli, fake_switcher, ws):
    jrun(cli, "list")
    shown = page.build(usage_cli.gather(ws), ws)["accounts"][0]
    bar = next(b for b in shown["bars"] if b["used"] and b["resets_at"])
    jrun(cli, "limit", shown["id"], f"{int(bar['used'])}%", "--period", bar["period"], "--by", "human:owner")
    after = page.build(usage_cli.gather(ws), ws)["accounts"]
    acc = next(a for a in after if a["id"] == shown["id"])
    assert acc["state"] == "limit" and acc["stop_until"] == bar["resets_at"]
    assert all(a["stop_until"] is None for a in after if a["state"] != "limit")


def test_a_shown_name_may_have_letters_of_any_language(tmp_path):
    """ORCH-6729: "Kredit Büro Müller" was refused, on the page and behind it."""
    import re
    from pathlib import Path

    from orch_usage import acts

    target = "openai:helper-tool:main:any:none:-:"
    argv = acts.argv_for(tmp_path, "add", target + "Kredit Büro Müller", None)
    assert "Kredit Büro Müller" in argv
    for bad in ("", "-x", " x", "a:b", "a\nb", "ü" * 65, "a;b", 'a"b'):
        with pytest.raises(acts.Refused):
            acts.argv_for(tmp_path, "add", target + bad, None)
    js = (Path(acts.__file__).parent / "web/usage.js").read_text(encoding="utf-8")
    assert js.count("LABEL.test(l)") == 3 and re.search(r"const LABEL = /\^\[\\p\{L\}\\p\{N\}\]", js)
