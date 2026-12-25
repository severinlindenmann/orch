"""ORCH-6068: the security results of every waiting pull request were lost: the file grew over what is read,
was then read as empty, and the next result was written over all the others. What is written always fits what
is read, a file that cannot be read is never written over, and open pull requests are let go last."""

import json

import pytest
from test_secreview_reuse import go, opr

from orch import releasekeeper as rk
from orch import runs, secreview, tickets
from orch.errors import Refused

SHA = "a" * 40


def ok(i=0, line="nothing High or Medium"):
    at = f"2026-12-{1 + i // 1440:02d}T{i // 60 % 24:02d}:{i % 60:02d}:00Z"
    return {"sha": SHA, "verdict": "ok", "line": line, "by": "agent:claude", "at": at}


def path(root):
    return runs.run_dir(root) / "security-verdicts.json"


def put(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def aside(root, name="security-verdicts"):
    found = sorted(runs.run_dir(root).glob(f"{name}.unreadable-*.json"))
    return [p.read_text(encoding="utf-8") for p in found]


def test_one_more_result_never_costs_the_others(proj):
    """25 Dec, 12:27: the results came to over 256 KB, and the next one left a file with one result."""
    many = {str(n): ok(n, "x" * 200) for n in range(1, 951)}
    put(path(proj), json.dumps(many, indent=1))
    assert path(proj).stat().st_size > 256 * 1024
    assert secreview.keep(proj, 2000, ok(5000), None)
    assert set(secreview.read_verdicts(proj)) == {*many, "2000"}


def test_what_is_written_is_always_read_back(proj):
    """The longest lines, each letter six bytes in the file: more than the file may hold."""
    secreview._write_verdicts(proj, {str(n): ok(n, "\u00fc" * 300) for n in range(1, 1001)})
    got = secreview.read_verdicts(proj)
    assert "1000" in got and "1" not in got and len(got) > 400
    assert path(proj).stat().st_size <= secreview.VERDICT_ROOM <= secreview.VERDICT_MAX


@pytest.mark.parametrize("line", ["fine", "\u00fc" * 300])  # over the count, over the size
def test_open_pull_requests_are_let_go_last(proj, line):
    rk._write_state(rk.Cfg(proj), {"security": {"prs": {}, "live": [1, 2, 1500]}})
    secreview._write_verdicts(proj, {str(n): ok(n, line) for n in range(1, 1501)})
    got = secreview.read_verdicts(proj)
    assert {"1", "2", "1499", "1500"} <= set(got) and "3" not in got and len(got) <= secreview.KEEP


@pytest.mark.parametrize("text", ['{"1": {"sha": ', "[]", "\x00\x00"])
def test_a_broken_file_is_kept_aside_and_gives_no_ok(proj, text):
    put(path(proj), text)
    assert secreview.read_verdicts(proj) == {}
    assert secreview.keep(proj, 2, ok(), SHA) is False  # no OK to carry on: a review
    assert secreview.keep(proj, 3, ok(), None)
    assert set(secreview.read_verdicts(proj)) == {"3"}
    assert aside(proj) == [text]


def test_a_file_over_what_is_read_is_kept_aside(proj, monkeypatch):
    text = json.dumps({"1": ok()})
    put(path(proj), text)
    monkeypatch.setattr(secreview, "VERDICT_MAX", 20)
    assert secreview.read_verdicts(proj) == {}
    secreview.keep(proj, 3, ok(), None)
    assert aside(proj) == [text]


def test_a_file_that_cannot_be_opened_now_is_not_written_over(proj):
    path(proj).mkdir(parents=True)  # opening it fails on every system, like a file another program holds
    with pytest.raises(Refused, match="could not be read"):
        secreview.keep(proj, 3, ok(), None)
    with pytest.raises(Refused, match="could not be read"):
        secreview.withdraw(proj, 3, SHA)
    assert path(proj).is_dir()


# ---------------------------------------------------------------- the keeper's own state (500 KB on 25 Dec)


def entry(i, **kw):
    return {"sha": SHA, "title": "t" * 120, "files": ["f" * 60] * 12, "at": ok(i)["at"], **kw}


def test_the_keepers_state_fits_what_is_read_and_keeps_the_release(proj):
    cfg = rk.Cfg(proj)
    prs = {str(n): entry(n) for n in range(1, 1001)}
    sec = {"prs": prs, "live": [1, 1000]}
    rk._write_state(cfg, {"release": {"n": 105}, "deploy": {"n": 104}, "security": sec})
    got = rk.read_state(cfg)
    assert got["release"] == {"n": 105} and got["deploy"] == {"n": 104}
    assert {"1", "1000"} <= set(got["security"]["prs"]) and "2" not in got["security"]["prs"]
    assert cfg.state_path.stat().st_size <= rk.STATE_ROOM


def test_a_state_already_over_what_is_written_is_still_read(proj):
    cfg = rk.Cfg(proj)
    prs = {str(n): entry(n) for n in range(700)}
    put(cfg.state_path, json.dumps({"release": {"n": 105}, "security": {"prs": prs}}))
    assert cfg.state_path.stat().st_size > 512 * 1024
    assert rk.read_state(cfg)["release"] == {"n": 105}


def test_a_pass_never_writes_over_a_state_it_could_not_read(proj, monkeypatch):
    t = tickets.create(proj, "Release keeper", "human:test")
    toml = f'[github]\nrelease_keeper = "{t["id"]}"\nrelease_repo = "acme/app"\n'
    (proj / ".orch" / "config.toml").write_text(
        toml + f'release_clone = "{proj.as_posix()}"\n', encoding="utf-8"
    )
    monkeypatch.setattr(rk, "pass_once", lambda *a: [])
    cfg = rk.Cfg(proj)
    put(cfg.state_path, '{"release": ')
    rk.run(proj, dry_run=True)
    assert aside(proj, "release-keeper") == []  # a dry run changes nothing
    rk.run(proj)
    assert aside(proj, "release-keeper") == ['{"release": ']
    cfg.state_path.unlink()
    cfg.state_path.mkdir()
    with pytest.raises(Refused, match="could not be read"):
        rk.run(proj)


def test_a_pass_notes_the_pull_requests_that_still_count(tmp_path):
    """Open ones (drafts too), and the members a waiting queue group's OK leans on."""
    group = {"sha": SHA, "kept": "group", "members": [[7, SHA]], "at": ok()["at"]}
    draft = {**opr(4, ["docs/a.md"], SHA), "isDraft": True}
    state = {"security": {"prs": {"2": group, "9": {"sha": SHA, "tid": "t_sec9"}}}}
    got = go(tmp_path, open_prs=[opr(2, ["docs/a.md"], SHA), draft], state=state)
    assert got["state"]["security"]["live"] == [2, 4, 7]
