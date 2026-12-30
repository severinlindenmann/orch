"""ORCH-2382: a stop per subscription and model (owner 27 Nov: main account Fable to 48 %, second Fable to 50 %).

The switcher reports a week window per model (`usage.scoped`); a model's stop keeps only that model's starts off the
account. Other models keep starting there, and the Usage loop never switches the computer for a model stop.
"""

from conftest import jrun, switcher_data
from test_routing import _answer_ok, _switch_to, req

from orch_usage import routing, store, switching
from orch_usage.readers import cswap

FABLE_RESET = "2026-11-19T17:00:00+00:00"


def with_models(data, **fable):
    """switcher_data plus a Fable week window per account number: with_models(d, first=48.0, second=10.0)."""
    slots = {"first": 1, "second": 2, "third": 3}
    for name, pct in fable.items():
        acc = next(a for a in data["accounts"] if a["number"] == slots[name])
        acc["usage"]["scoped"] = [
            {"name": "Fable", "pct": pct, "resetsAt": FABLE_RESET},
            {"name": "Some new model", "pct": 99.0, "resetsAt": FABLE_RESET},
        ]
    return data


def test_reader_keeps_known_model_windows_only():
    found = cswap.parse(with_models(switcher_data(), first=48.0))
    assert set(found[0].models) == {"fable"} and found[0].models["fable"].pct == 48.0
    assert found[0].models["fable"].resets_at == FABLE_RESET
    assert found[1].models == {} and set(found[0].windows) == {"5h", "week"}


def test_model_windows_survive_the_loop_memory():
    (f,) = cswap.parse(with_models(switcher_data(), first=48.0))[:1]
    back = switching._from_row(switching._found_row(f))
    assert back.models["fable"].pct == 48.0 and back.models["fable"].resets_at == FABLE_RESET


def test_set_and_remove_a_model_stop_with_history(cli, fake_switcher, ws):
    jrun(cli, "list")
    code, d = jrun(cli, "limit", "first", "48%", "--model", "Fable", "--by", "human:owner")
    assert code == 0 and d["account"]["rule"]["model_stops"] == {"fable": 48}
    assert store.history(ws)[0]["what"] == "stops at 48% (Fable week)"
    assert (
        store.limits_words(d["account"]["rule"], True) == "stops at 90% (5 hours, default), 48% (Fable week)"
    )
    code, d = jrun(cli, "limit", "first", "none", "--model", "fable")
    assert code == 0 and "model_stops" not in d["account"]["rule"]
    assert store.history(ws)[0]["what"] == "stop removed (Fable week)"


def test_model_stop_refusals(cli, fake_switcher, ws):
    jrun(cli, "list")
    code, d = jrun(cli, "limit", "first", "48%", "--model", "gpt")
    assert code == 2 and "Say which model" in d["error"]
    code, d = jrun(cli, "limit", "first", "$5", "--model", "fable")
    assert code == 2 and "percent" in d["error"]
    code, d = jrun(cli, "limit", "first", "none", "--model", "fable")
    assert code == 2 and "no Fable stop" in d["error"]


def _two_accounts(cli, fake_switcher, first_fable=50.0, second_fable=10.0):
    fake_switcher.answer(
        with_models(
            switcher_data(first=(10.0, 20.0), second=(5.0, 10.0)), first=first_fable, second=second_fable
        )
    )
    jrun(cli, "list")
    jrun(cli, "off", "TEAMCO")
    jrun(cli, "limit", "first", "48%", "--model", "fable")
    jrun(cli, "limit", "second", "50%", "--model", "fable")
    jrun(cli, "switching", "on")


def test_a_fable_start_past_the_main_stop_goes_to_the_next_account(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher)
    calls = []
    ans = routing.decide(ws, req(model="fable"), switch=_switch_to(fake_switcher, calls))
    assert ans["go"] is True and ans["account"] == "second" and _answer_ok(ans)
    assert calls == [2]


def test_other_models_stay_on_the_main_account(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher)
    ans = routing.decide(ws, req(model="opus"), switch=lambda slot: (_ for _ in ()).throw(AssertionError))
    assert ans == {"go": True, "account": "first"}
    ans = routing.decide(ws, req(), switch=lambda slot: (_ for _ in ()).throw(AssertionError))
    assert ans == {"go": True, "account": "first"}  # no model picked yet: a model stop cannot apply


def test_every_fable_stop_reached_waits_for_the_fable_reset(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher, first_fable=60.0, second_fable=55.0)
    ans = routing.decide(ws, req(model="claude-fable-5-2"))
    assert ans["go"] is False and _answer_ok(ans)
    assert ans["why"].startswith("No room for Helpers: first: Fable 60%, stops at 48%")
    assert ans["until"] == "2026-11-19T17:00:00Z"


def test_a_missing_model_window_never_blocks(cli, fake_switcher, ws):
    fake_switcher.answer(switcher_data(first=(10.0, 20.0)))  # the switcher reports no model windows
    jrun(cli, "list")
    jrun(cli, "limit", "first", "1%", "--model", "fable")
    assert routing.decide(ws, req(model="fable"))["account"] == "first"


def test_the_loop_ignores_model_stops(cli, fake_switcher, ws):
    _two_accounts(cli, fake_switcher, first_fable=99.0)
    a = store.find(store.load(ws)["accounts"], "first")
    f = cswap.parse(with_models(switcher_data(first=(10.0, 20.0)), first=99.0))[0]
    assert switching.judge(a, f, {}, 30.0).good is True
    assert switching.judge(a, f, {}, 30.0, model="fable").under is False
