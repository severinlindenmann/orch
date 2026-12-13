"""ORCH-3035 (Login 2): two-step sign-in on a network address: setup link for the first person, name +
password
then the authenticator code (TOTP), one-time recovery codes, invites and resets by a person who manages
people,
limits on wrong tries, and nothing secret on disk in the clear or in the log."""

import json
import os
import time

import pytest

from orch import dashlogin, signin
from orch import home as home_mod
from orch.errors import Refused

PW = "blue kettle on a quiet hill"


@pytest.fixture
def tws(tmp_path, monkeypatch):
    from orch import addons, tickets

    acct = tmp_path / "acct"
    ws = acct / ".orch-test" / "ws"
    (ws / ".orch").mkdir(parents=True)
    (acct / ".orch-test" / "home").mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    for k in ("ORCH_AGENT", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.setattr(tickets, "_helper_tool", lambda: None)
    monkeypatch.setattr(signin, "SCRYPT_N", 2**14)  # the lowest the checker takes: fast tests
    signin.reset_memory()
    yield ws
    signin.reset_memory()


def _code(key_text: str, offset: int = 0) -> str:
    import base64

    secret = base64.b32decode(key_text + "=" * (-len(key_text) % 8))
    return signin.code_at(secret, int(time.time() // signin.STEP) + offset)


def _set_up(ws, name="Anna", pw=PW, link=None):
    link = link or signin.setup_link(ws)
    got = signin.setup_begin(ws, link, name, pw, workspace="ws")
    done = signin.setup_finish(ws, link, _code(got["key"]), device="Safari on Mac")
    return done["person"], got["key"], done["recovery"]


def _sign_in(ws, name="Anna", pw=PW, key=None, recovery=None, offset=0, addr="a"):
    half = signin.password_step(ws, name, pw, addr=addr)
    if recovery is not None:
        return signin.code_step(ws, half, recovery=recovery, addr=addr)
    return signin.code_step(ws, half, code=_code(key, offset), addr=addr)


def test_rfc6238_vector():
    # RFC 6238 appendix B, SHA-1, T = 59 s -> 94287082 (8 digits); 6 digits = the last six
    secret = b"12345678901234567890"
    assert signin.code_at(secret, 59 // 30) == "287082"
    assert signin.code_at(secret, 1111111109 // 30) == "081804"


def test_first_person_sets_up_and_signs_in_with_both_steps(tws, monkeypatch):
    # one frozen clock in the middle of a code step: setup and the replay try must use the same step
    # (on a slow runner the clock crossed a 30 s step between them, so the "replay" was a fresh code)
    frozen = (int(time.time()) // signin.STEP) * signin.STEP + signin.STEP // 2
    monkeypatch.setattr(time, "time", lambda: float(frozen))
    p, key, codes = _set_up(tws)
    assert p["name"] == "Anna" and p["admin"] and p["owner"] and len(codes) == 10
    assert signin.has_people(tws)
    # the code just used at setup cannot be used again (replay): the next step's code works
    with pytest.raises(Refused):
        _sign_in(tws, key=key)
    signin.reset_memory()
    got = _sign_in(tws, key=key, offset=1)
    assert got["person"]["id"] == p["id"] and not got["recovered"]
    now = int(time.time())
    monkeypatch.setattr(dashlogin, "_now", lambda: now)  # one clock for the code and the check (release 71)
    s = dashlogin.open_password_session(tws, p["id"], "Firefox on Linux")
    rows = dashlogin.list_sessions(tws)
    assert rows[0]["door"] == "password" and rows[0]["person"] == p["id"]
    # the session lasts 30 days from its last use (Login 1's record)
    assert s["expires"] - now == dashlogin.IDLE_DAYS * 86400
    cookie = {"Cookie": f"{dashlogin.cookie_name(tws)}={s['cookie']}", "X-Orch-Page": s["page"]}
    assert dashlogin.from_headers(tws, cookie)["sid"] == s["sid"]


def test_setup_link_only_before_the_first_person_and_once(tws):
    link = signin.setup_link(tws)
    second = signin.setup_link(tws)  # a new link ends the old one
    with pytest.raises(Refused):
        signin.setup_begin(tws, link, "Anna", PW)
    _set_up(tws, link=second)
    with pytest.raises(Refused, match="invite"):
        signin.setup_link(tws)
    with pytest.raises(Refused):
        signin.setup_begin(tws, second, "Ben", PW)  # spent


def test_setup_link_refused_to_an_agent(tws, monkeypatch):
    from orch import pagelaunch, tickets

    monkeypatch.setattr(tickets, "_helper_tool", lambda: "unknown")  # an orch run with an unknown tool too
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: False)
    with pytest.raises(Refused, match="Only a person"):
        signin.setup_link(tws)


def test_setup_link_expires(tws, monkeypatch):
    link = signin.setup_link(tws)
    later = int(time.time()) + signin.SETUP_LIFE + 1
    monkeypatch.setattr(signin, "_now", lambda: later)
    assert signin.link_info(tws, link) is None


def test_password_rules(tws):
    link = signin.setup_link(tws)
    for bad in ("short", "password1234", "aaaaaaaaaaaaaaaa", "Anna12345678"):
        with pytest.raises(Refused):
            signin.setup_begin(tws, link, "Anna", bad)


def test_wrong_code_at_setup_keeps_the_link(tws):
    link = signin.setup_link(tws)
    got = signin.setup_begin(tws, link, "Anna", PW)
    bad = "000000" if _code(got["key"]) != "000000" else "111111"
    with pytest.raises(Refused, match="code"):
        signin.setup_finish(tws, link, bad)
    signin.setup_finish(tws, link, _code(got["key"]))


def test_wrong_password_and_unknown_name_same_answer(tws):
    _set_up(tws)
    with pytest.raises(Refused) as a:
        signin.password_step(tws, "Anna", "not the password at all")
    with pytest.raises(Refused) as b:
        signin.password_step(tws, "Nobody", "not the password at all")
    assert str(a.value) == str(b.value) == signin.BAD_SIGNIN


def test_name_ignores_case(tws):
    _, key, _ = _set_up(tws)
    assert _sign_in(tws, name="anna", key=key, offset=1)["person"]["name"] == "Anna"


def test_recovery_code_works_once_then_new_authenticator(tws):
    p, key, codes = _set_up(tws)
    got = _sign_in(tws, recovery=codes[0].lower().replace("-", " "))
    assert got["recovered"] and got["recovery_left"] == 9
    with pytest.raises(Refused, match="recovery"):
        _sign_in(tws, recovery=codes[0])
    # a new authenticator replaces the old one; ten new codes; the old codes stop working
    old = dashlogin.open_password_session(tws, p["id"])
    keep = dashlogin.open_password_session(tws, p["id"])
    new = signin.authenticator_begin(tws, p["id"])
    fresh = signin.authenticator_finish(tws, p["id"], _code(new["key"]), keep_sid=keep["sid"])
    assert len(fresh) == 10 and not set(fresh) & set(codes)
    assert {r["sid"] for r in dashlogin.list_sessions(tws)} == {keep["sid"]}, old
    signin.reset_memory()
    with pytest.raises(Refused):
        _sign_in(tws, recovery=codes[1])
    signin.reset_memory()
    assert _sign_in(tws, key=new["key"], offset=1)["person"]["id"] == p["id"]


def test_five_wrong_tries_lock_the_person_for_a_while(tws, monkeypatch):
    _, key, _ = _set_up(tws)
    for _ in range(signin.FAIL_MAX):
        with pytest.raises(Refused):
            signin.password_step(tws, "Anna", "wrong password here", addr=f"x{_}")
    with pytest.raises(signin.TooMany):
        signin.password_step(tws, "Anna", PW, addr="y")  # even the right password waits
    later = int(time.time()) + signin.FAIL_WINDOW + 1
    monkeypatch.setattr(signin, "_now", lambda: later)
    assert signin.password_step(tws, "Anna", PW, addr="y")


def test_wrong_codes_count_too(tws):
    _set_up(tws)
    for i in range(signin.FAIL_MAX):
        half = signin.password_step(tws, "Anna", PW, addr=f"z{i}")
        with pytest.raises(Refused):
            signin.code_step(tws, half, code="12345", addr=f"z{i}")  # never a valid code
    with pytest.raises(signin.TooMany):
        signin.password_step(tws, "Anna", PW, addr="w")


def test_no_lockout_per_address_behind_a_proxy(tws, monkeypatch):
    """ORCH-3716: behind a reverse proxy every client has the proxy's address. Many wrong tries for other
    names from that one address never lock out a person who knows their password."""
    _, key, _ = _set_up(tws)
    real = signin.check_password
    monkeypatch.setattr(
        signin, "check_password", lambda stored, pw: False if pw == "x" * 12 else real(stored, pw)
    )
    for i in range(100):
        with pytest.raises(Refused) as e:
            signin.password_step(tws, f"Nobody {i}", "x" * 12, addr="10.0.0.1")
        assert not isinstance(e.value, signin.TooMany)
    assert _sign_in(tws, key=key, offset=1, addr="10.0.0.1")["person"]["name"] == "Anna"


def _bad_code(key):
    near = {_code(key, o) for o in (-2, -1, 0, 1, 2)}
    return next(c for c in ("000000", "111111", "222222", "333333", "444444", "555555") if c not in near)


def _parallel(n, fn):
    import threading

    got, start = [], threading.Barrier(n)

    def one():
        start.wait()
        try:
            got.append(fn())
        except Exception as e:  # noqa: BLE001 - the test sorts the outcomes
            got.append(e)

    threads = [threading.Thread(target=one) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(got) == n  # every try came back
    return got


def test_parallel_wrong_passwords_cannot_pass_the_limit(tws, monkeypatch):
    """ORCH-3716: every try is counted before the slow password check, so 20 guesses at the same moment get at
    most FAIL_MAX checks; the rest wait."""
    _set_up(tws)
    checked = []

    def slow_wrong(stored, pw):
        checked.append(pw)
        time.sleep(0.2)
        return False

    monkeypatch.setattr(signin, "check_password", slow_wrong)
    got = _parallel(20, lambda: signin.password_step(tws, "Anna", "wrong password here"))
    wrong = [e for e in got if isinstance(e, Refused) and not isinstance(e, signin.TooMany)]
    assert len(wrong) == signin.FAIL_MAX
    assert sum(isinstance(e, signin.TooMany) for e in got) == 20 - signin.FAIL_MAX
    assert checked.count("wrong password here") == signin.FAIL_MAX  # the others only ran the dummy check


def test_parallel_guesses_for_an_unknown_name_cannot_pass_the_limit(tws, monkeypatch):
    _set_up(tws)
    monkeypatch.setattr(signin, "check_password", lambda stored, pw: time.sleep(0.2) or False)
    got = _parallel(20, lambda: signin.password_step(tws, "Nobody", "wrong password here"))
    assert sum(isinstance(e, signin.TooMany) for e in got) == 20 - signin.FAIL_MAX


def test_a_right_password_leaves_no_counted_try(tws):
    _, key, _ = _set_up(tws)
    for _ in range(signin.FAIL_MAX + 2):
        assert signin.password_step(tws, "Anna", PW)
    p = signin._by_name(signin._load(home_mod.key_dir(tws)), "Anna")
    assert p.get("fails") == []
    assert _sign_in(tws, key=key, offset=1)["person"]["name"] == "Anna"


def test_parallel_wrong_codes_cannot_pass_the_limit(tws, monkeypatch):
    """ORCH-3716: a wrong code is counted under the same lock as its check, so parallel wrong codes on one
    half token stop at FAIL_MAX and the token cannot be used for more guesses."""
    _, key, _ = _set_up(tws)
    half = signin.password_step(tws, "Anna", PW)
    real = signin._match_step
    monkeypatch.setattr(signin, "_match_step", lambda *a, **k: time.sleep(0.05) or real(*a, **k))
    bad = _bad_code(key)
    got = _parallel(20, lambda: signin.code_step(tws, half, code=bad))
    wrong = [e for e in got if isinstance(e, Refused) and not isinstance(e, signin.TooMany)]
    assert len(wrong) <= signin.FAIL_MAX
    assert sum(isinstance(e, signin.TooMany) for e in got) >= 20 - signin.FAIL_MAX
    with pytest.raises(signin.TooMany):  # even the right code now waits
        signin.code_step(tws, half, code=_code(key, 1))


def test_parallel_wrong_step_up_codes_cannot_pass_the_limit(tws):
    p, key, _ = _set_up(tws)
    bad = _bad_code(key)
    got = _parallel(20, lambda: signin.verify_code(tws, p["id"], bad))
    assert got.count(False) <= signin.FAIL_MAX
    assert sum(isinstance(e, signin.TooMany) for e in got) >= 20 - signin.FAIL_MAX


def test_half_step_expires_and_works_once(tws, monkeypatch):
    _, key, _ = _set_up(tws)
    half = signin.password_step(tws, "Anna", PW)
    signin.code_step(tws, half, code=_code(key, 1))
    with pytest.raises(Refused, match="too long"):
        signin.code_step(tws, half, code=_code(key, 1))


def test_nothing_secret_on_disk_or_in_the_log(tws):
    p, key, codes = _set_up(tws)
    d = home_mod.key_dir(tws)
    raw = (d / signin.FILE).read_text()
    assert PW not in raw and key not in raw
    assert not any(c in raw or c.replace("-", "") in raw for c in codes)
    data = json.loads(raw)
    assert data["people"][0]["pw"]["alg"] == "scrypt" and "ct" in data["people"][0]["totp"]
    if os.name != "nt":  # Windows: a private ACL (orch.winacl), no POSIX mode bits
        assert (d / signin.FILE).stat().st_mode & 0o077 == 0
        assert (d / signin.KEY_FILE).stat().st_mode & 0o077 == 0
    log = json.dumps(signin.log(tws))
    assert PW not in log and key not in log


def test_invite_reset_and_remove(tws):
    owner, okey, _ = _set_up(tws)
    link = signin.invite(tws, owner["id"], "Ben", admin=False)
    assert signin.link_info(tws, link) == {
        "kind": "invite",
        "name": "Ben",
        "expires": pytest.approx(int(time.time()) + signin.INVITE_LIFE, abs=5),
    }
    ben, bkey, _ = _set_up(tws, name="Ben", pw="green door by the old mill", link=link)
    assert not ben["admin"] and not ben["owner"]
    with pytest.raises(Refused, match="manages people"):
        signin.invite(tws, ben["id"], "Cleo")
    s = dashlogin.open_password_session(tws, ben["id"])
    assert dashlogin.alive(tws, s["sid"])
    # reset: Ben's sessions end, his old authenticator no longer signs in, the reset link sets a new one
    rlink = signin.reset(tws, owner["id"], ben["id"])
    assert dashlogin.alive(tws, s["sid"]) is None
    with pytest.raises(Refused):
        _sign_in(tws, name="Ben", pw="green door by the old mill", key=bkey, offset=1)
    signin.reset_memory()
    got = signin.setup_begin(tws, rlink, "ignored", "a brand new set of words")
    assert got["name"] == "Ben"
    signin.setup_finish(tws, rlink, _code(got["key"]))
    assert (
        _sign_in(tws, name="Ben", pw="a brand new set of words", key=got["key"], offset=1)["person"]["id"]
        == ben["id"]
    )
    seen = [e["what"] for e in signin.log(tws)]
    assert seen[0] == "signed_in" and seen.index("reset_done") < seen.index("reset")
    # remove: never the owner; Ben's sessions end
    s2 = dashlogin.open_password_session(tws, ben["id"])
    with pytest.raises(Refused):
        signin.remove(tws, owner["id"], owner["id"])
    signin.remove(tws, owner["id"], ben["id"])
    assert dashlogin.alive(tws, s2["sid"]) is None
    assert [p["name"] for p in signin.people(tws)] == ["Anna"]


def test_unreadable_people_file_lets_nobody_in(tws):
    _set_up(tws)
    (home_mod.key_dir(tws) / signin.FILE).write_text("{broken")
    with pytest.raises(Refused):
        signin.password_step(tws, "Anna", PW)
    with pytest.raises(Refused):
        signin.setup_link(tws)  # never overwritten blind


def test_unknown_name_locks_out_like_a_known_one(tws):
    _set_up(tws)
    for i in range(signin.FAIL_MAX):
        with pytest.raises(Refused):
            signin.password_step(tws, "Nobody", "wrong password here", addr=f"g{i}")
    with pytest.raises(signin.TooMany):
        signin.password_step(tws, "nobody", "wrong password here", addr="h")


def test_invite_link_dies_with_its_maker(tws):
    owner, _, _ = _set_up(tws)
    link = signin.invite(tws, owner["id"], "Ben", admin=True)
    ben, _, _ = _set_up(tws, name="Ben", pw="green door by the old mill", link=link)
    from_ben = signin.invite(tws, ben["id"], "Cleo")
    assert signin.link_info(tws, from_ben)
    signin.remove(tws, owner["id"], ben["id"])
    assert signin.link_info(tws, from_ben) is None


def test_old_sessions_die_by_generation_even_if_not_dropped(tws, monkeypatch):
    p, key, _ = _set_up(tws)
    s = dashlogin.open_password_session(tws, p["id"], gen=p["gen"])
    monkeypatch.setattr(dashlogin, "end_person", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    new = signin.authenticator_begin(tws, p["id"])
    signin.authenticator_finish(tws, p["id"], _code(new["key"]))
    assert dashlogin.alive(tws, s["sid"]) is None


def test_orch_login_setup_prints_a_link_once(tws, monkeypatch, capsys):
    from argparse import Namespace

    from orch import cli_status, pagelaunch

    monkeypatch.setattr(pagelaunch, "remote_base", lambda root, server: "http://ws.office.example:8791")
    cli_status._login(Namespace(status=False, setup=True, json=False), tws)
    out = capsys.readouterr().out
    assert "http://ws.office.example:8791/#setup=" in out and "https" in out
    link = out.split("#setup=", 1)[1].split()[0]
    assert signin.link_info(tws, link)["kind"] == "setup"
    lines = cli_status.login_lines(tws)
    assert "orch login --setup" in lines[1]
    _set_up(tws, link=link)
    assert "password and authenticator code" in cli_status.login_lines(tws)[1]
    with pytest.raises(Refused, match="invite"):
        cli_status._login(Namespace(status=False, setup=True, json=False), tws)


def test_invited_person_cannot_pick_another_name(tws):
    """Security review of #4157, M1: the invite fixes the name; the invited person signs in under it only."""
    owner, _, _ = _set_up(tws)
    link = signin.invite(tws, owner["id"], "Ben")
    got = signin.setup_begin(tws, link, "severin", "green door by the old mill")
    assert got["name"] == "Ben"
    done = signin.setup_finish(tws, link, _code(got["key"]))
    assert done["person"]["name"] == "Ben"
    assert sorted(p["name"] for p in signin.people(tws)) == ["Anna", "Ben"]
    with pytest.raises(Refused):
        signin.password_step(tws, "severin", "green door by the old mill", addr="x")


def test_invite_refuses_the_owners_names(tws, monkeypatch):
    """Security review of #4157, M1: never the owner's name at this computer; other profile names only by the
    owner."""
    from orch import whoami

    owner, _, _ = _set_up(tws)
    whoami.choose(tws, "Severin", add=True)
    whoami.add(tws, "Lea")
    monkeypatch.setattr(signin.getpass, "getuser", lambda: "slin")
    for name in ("severin", "SLIN"):
        with pytest.raises(Refused, match="already used"):
            signin.invite(tws, owner["id"], name)
    mgr_link = signin.invite(tws, owner["id"], "Mia", admin=True)
    mia, _, _ = _set_up(tws, name="Mia", pw="green door by the old mill", link=mgr_link)
    with pytest.raises(Refused, match="already used"):
        signin.invite(tws, mia["id"], "lea")  # a manager cannot hand out another profile's name
    assert signin.invite(tws, owner["id"], "Lea")  # the owner gives Lea's profile a sign-in


def test_only_the_owner_resets_the_owner_or_a_manager(tws):
    """Security review of #4157, M2: a manager never gets a reset link for the owner or another manager."""
    owner, _, _ = _set_up(tws)
    mlink = signin.invite(tws, owner["id"], "Mia", admin=True)
    mia, _, _ = _set_up(tws, name="Mia", pw="green door by the old mill", link=mlink)
    ole, _, _ = _set_up(
        tws, name="Ole", pw="red boat in a calm bay", link=signin.invite(tws, owner["id"], "Ole", admin=True)
    )
    ben, _, _ = _set_up(
        tws, name="Ben", pw="a small cat on the stairs", link=signin.invite(tws, owner["id"], "Ben")
    )
    s = dashlogin.open_password_session(tws, owner["id"])
    for target in (owner["id"], ole["id"]):
        with pytest.raises(Refused, match="Only the owner"):
            signin.reset(tws, mia["id"], target)
    assert dashlogin.alive(tws, s["sid"])  # the owner's session was not ended
    assert signin.person(tws, owner["id"])["ready"]  # the owner's authenticator still works
    assert not [e for e in signin.log(tws) if e["what"] == "reset"]
    assert signin.reset(tws, mia["id"], ben["id"])  # a manager resets a person who does not manage people
    assert signin.reset(tws, owner["id"], ole["id"])  # the owner resets a manager
    assert signin.reset(tws, mia["id"], mia["id"])  # and anyone resets themselves


# ---- ORCH-3980: the step-up check and a new authenticator, their refusals -----------------------------


@pytest.fixture
def frozen(monkeypatch):
    """One clock in the middle of a code step: the codes of this test never cross a 30 s step."""
    at = (int(time.time()) // signin.STEP) * signin.STEP + signin.STEP // 2
    monkeypatch.setattr(time, "time", lambda: float(at))
    return at


def _wrong(key_text, offset=0):
    """A six-digit code that is not the right one for that step."""
    return "000000" if _code(key_text, offset) != "000000" else "111111"


def _stored(ws, pid):
    p = signin._person(signin._load_for_write(signin._dir(ws, create=False)), pid)
    return {k: p.get(k) for k in ("totp", "totp_last", "recovery", "totp_pending", "fails")}


def test_step_up_code_works_once(tws, frozen):
    p, key, _ = _set_up(tws)
    code = _code(key, 1)  # the setup used this step's code: the next one is fresh
    assert signin.verify_code(tws, p["id"], code) is True
    assert signin.verify_code(tws, p["id"], code) is False  # the same code again: refused (replay)


def test_five_wrong_step_up_codes_lock_the_person(tws, frozen):
    p, key, _ = _set_up(tws)
    for _ in range(signin.FAIL_MAX):
        assert signin.verify_code(tws, p["id"], _wrong(key, 1)) is False
    with pytest.raises(signin.TooMany):
        signin.verify_code(tws, p["id"], _code(key, 1))  # even the right code waits


def test_step_up_for_an_unknown_person_is_false(tws, frozen):
    p, key, _ = _set_up(tws)
    assert signin.verify_code(tws, "p_nobody0", _code(key, 1)) is False
    assert signin.verify_code(tws, p["id"], _code(key, 1)) is True  # the real person is not held up


def test_a_wrong_code_for_the_new_authenticator_keeps_the_old_one_and_its_recovery_codes(tws, frozen):
    p, key, codes = _set_up(tws)
    new = signin.authenticator_begin(tws, p["id"])
    before = _stored(tws, p["id"])
    with pytest.raises(Refused):
        signin.authenticator_finish(tws, p["id"], _wrong(new["key"]))
    after = _stored(tws, p["id"])
    assert after["totp"] == before["totp"] and after["recovery"] == before["recovery"]
    assert after["totp_pending"] == before["totp_pending"]  # the person may type the code again
    signin.reset_memory()
    assert _sign_in(tws, key=key, offset=1)["person"]["id"] == p["id"]  # the old authenticator still works


@pytest.mark.parametrize("how", ["expired", "missing"])
def test_a_new_authenticator_without_a_live_pending_one_is_refused(tws, frozen, monkeypatch, how):
    p, key, _ = _set_up(tws)
    if how == "expired":
        new = signin.authenticator_begin(tws, p["id"])
        later = int(frozen) + signin.SETUP_LIFE + 1
        monkeypatch.setattr(signin, "_now", lambda: later)
        code = _code(new["key"])
    else:
        code = _code(key, 1)
    before = _stored(tws, p["id"])
    with pytest.raises(Refused, match="took too long"):
        signin.authenticator_finish(tws, p["id"], code)
    after = _stored(tws, p["id"])
    assert after["totp"] == before["totp"] and after["recovery"] == before["recovery"]


def test_password_checks_run_a_few_at_a_time(tws, monkeypatch):
    """ORCH-3716: with no limit per address, a flood of made-up names waits in line for the scrypt check."""
    import threading

    _set_up(tws)
    now, top, lock = [0], [0], threading.Lock()

    def slow_wrong(stored, pw):
        with lock:
            now[0] += 1
            top[0] = max(top[0], now[0])
        time.sleep(0.05)
        with lock:
            now[0] -= 1
        return False

    monkeypatch.setattr(signin, "check_password", slow_wrong)
    names = iter([f"Nobody {i}" for i in range(16)])
    nlock = threading.Lock()

    def one():
        with nlock:
            name = next(names)
        return signin.password_step(tws, name, "wrong password here")

    got = _parallel(16, one)
    assert all(isinstance(e, Refused) for e in got)
    assert 1 <= top[0] <= 4
