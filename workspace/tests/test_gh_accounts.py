"""ORCH-3958: gh signed in with several github.com accounts (a personal and a work one). A merge card on a
repository only the work account can see used gh's active (personal) account and got "Could not resolve to a
Repository". orch now tries the person's other gh logins for that call, remembers the one that could see the
repository per owner, and uses it for the card and the Merge click; never a helper's token."""

import json
import os
import subprocess

import pytest

from orch import config, ghmerge, tickets

PR = "https://github.com/acme/app/pull/12"
HEAD = "b" * 40
ME = "human:pat"
NO_REPO = "GraphQL: Could not resolve to a Repository with the name 'acme/app'. (repository)\n"
TOKENS = {"pat-home": "tok-home", "pat-work": "tok-work"}


class TwoAccounts:
    """gh with two logins: pat-home (active) cannot see acme's repositories, pat-work can."""

    def __init__(self, logins=("pat-home", "pat-work"), sees=("pat-work",), json_status=True):
        self.logins, self.sees, self.json_status = list(logins), set(sees), json_status
        self.calls, self.who, self.state = [], [], "OPEN"
        self.text_order = None  # the order an older gh's text lists the accounts in (default: active first)
        self.bad = set()  # logins whose token GitHub refuses

    def _login(self, env):
        token = env.get("GH_TOKEN")
        if token is None:
            return self.logins[0]  # no token variable: gh's active sign-in
        return next((x for x, t in TOKENS.items() if t == token), f"token:{token}")

    def __call__(self, argv, env=None, **kw):
        args = argv[1:]
        env = os.environ if env is None else env
        self.calls.append(args)
        ok = lambda out: subprocess.CompletedProcess(argv, 0, out, "")  # noqa: E731
        if args[:2] == ["auth", "status"]:
            if "--json" in args:
                if not self.json_status:
                    return subprocess.CompletedProcess(argv, 1, "", "unknown flag: --json")
                rows = [{"login": x, "active": i == 0, "state": "success"} for i, x in enumerate(self.logins)]
                return ok(json.dumps({"hosts": {"github.com": rows}}))
            text = "".join(
                f"  ✓ Logged in to github.com account {x} (keyring)\n"
                f"  - Active account: {str(x == self.logins[0]).lower()}\n"
                for x in (self.text_order or self.logins)
            )
            return ok(f"github.com\n{text}")
        if args[:2] == ["auth", "token"]:
            assert not any(k in env for k in ghmerge.TOKEN_VARS)  # read from gh's own store
            login = args[args.index("--user") + 1]
            if login not in self.logins:
                return subprocess.CompletedProcess(argv, 1, "", f"no account found for {login}")
            return ok(TOKENS[login] + "\n")
        login = self._login(env)
        self.who.append((args[0], args[1], login))
        if login in self.bad:
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 401: Bad credentials\n")
        if args[:2] == ["api", "user"]:
            return ok(login + "\n")
        if login not in self.sees:
            return subprocess.CompletedProcess(argv, 1, "", NO_REPO)
        if args[:2] == ["pr", "view"] and "--jq" in args:
            return ok(f"{self.state}\t\t{HEAD}\thelper-bot\tdevelop\n")
        if args[:2] == ["pr", "view"] and "title,baseRefName,headRefOid,commits,statusCheckRollup" in args:
            return ok(json.dumps({"title": "Release", "baseRefName": "develop", "headRefOid": HEAD,
                                  "commits": [], "statusCheckRollup": []}))  # fmt: skip
        if args[:2] == ["pr", "view"] and args[3:] == ["--json", "reviewDecision,baseRefName"]:
            return ok(json.dumps({"reviewDecision": "", "baseRefName": "develop"}))
        if args[0] == "api" and args[1].endswith("CODEOWNERS?ref=develop"):
            return subprocess.CompletedProcess(argv, 1, "", "gh: Not Found (HTTP 404)")
        if args[:2] == ["pr", "view"] and args[3:] == ["--json", "baseRefName"]:
            return ok(json.dumps({"baseRefName": "develop"}))
        if args[:2] == ["api", f"repos/acme/app/compare/develop...{HEAD}"]:
            return ok("[]")
        if args[:2] == ["pr", "view"] and args[3:] == ["--json", "statusCheckRollup"]:
            return ok(json.dumps({"statusCheckRollup": []}))
        if args[:2] == ["pr", "merge"]:
            self.state = "MERGED"
            return ok("")
        raise AssertionError(args)


@pytest.fixture(autouse=True)
def _fresh_memory():
    ghmerge._SEEN.clear()
    ghmerge._TOKENS.clear()
    yield
    ghmerge._SEEN.clear()
    ghmerge._TOKENS.clear()


@pytest.fixture
def gh(monkeypatch):
    fake = TwoAccounts()
    monkeypatch.setattr(ghmerge.shutil, "which", lambda name: "/fake/bin/gh" if name == "gh" else None)
    monkeypatch.setattr(ghmerge.subprocess, "run", fake)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    return fake


def _ask(run, tid):
    return run(
        "ask", tid, "Merge it?", "--link", "Release", "--open", PR, "--merge",
        "--then", "It goes to develop.", "--json", "--by", "agent:x",
    )  # fmt: skip


@pytest.fixture
def tk(proj, run, gh):
    code, out, _ = run("ticket", "new", "Release", "--json", "--by", "agent:x")
    assert code == 0
    return proj, json.loads(out)["id"]


def test_card_uses_the_sign_in_that_sees_the_repository_and_remembers_it(tk, run, gh):
    root, tid = tk
    code, out, err = _ask(run, tid)
    assert code == 0, out + err
    assert ghmerge.accounts() == {"acme": "pat-work"}
    # later calls go to the remembered sign-in at once: no second look at the accounts
    gh.calls.clear()
    gh.who.clear()
    assert ghmerge.head_of(PR) == HEAD
    assert not any(c[:2] == ["auth", "status"] for c in gh.calls)
    assert [w for w in gh.who if w[0] == "pr"] == [("pr", "view", "pat-work")]


def test_merge_click_merges_as_the_remembered_sign_in_never_a_helper_token(tk, run, gh, monkeypatch):
    root, tid = tk
    assert _ask(run, tid)[0] == 0
    monkeypatch.setenv("GH_TOKEN", "helper-token-value")  # a helper's environment
    gh.who.clear()
    q = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == "q1")
    d = tickets.question_digest(q)
    code, out, err = run("review", "answer", tid, "q1", "--verdict", "ok", "--digest", d, "--by", ME)
    assert code == 0, out + err
    assert ("pr", "merge", "pat-work") in gh.who
    assert all(login in TOKENS for _, _, login in gh.who)  # never token:helper-token-value
    hist = [h["text"] for h in tickets.load(root, tid)["history"]]
    assert f"Merged the pull request on GitHub as pat-work: {PR}" in hist


def test_no_sign_in_sees_it_keeps_gh_words_and_remembers_nothing(tk, run, gh):
    root, tid = tk
    gh.sees = set()
    code, out, err = _ask(run, tid)
    assert code != 0
    assert "Could not resolve to a Repository" in out + err
    assert ghmerge.accounts() == {}


def test_one_sign_in_only_tries_nothing_else(tk, run, gh):
    root, tid = tk
    gh.logins, gh.sees = ["pat-home"], set()
    assert _ask(run, tid)[0] != 0
    assert not any(c[:2] == ["auth", "token"] for c in gh.calls)


def test_older_gh_without_json_status_still_lists_the_accounts(proj, gh):
    gh.json_status = False
    assert ghmerge._logins("/fake/bin/gh") == ["pat-home", "pat-work"]
    assert ghmerge.head_of(PR) == HEAD
    assert ghmerge.accounts() == {"acme": "pat-work"}


def test_a_remembered_sign_in_that_lost_access_falls_back(proj, gh):
    ghmerge.set_account("acme", "pat-home")
    assert ghmerge.head_of(PR) == HEAD
    assert ghmerge.accounts() == {"acme": "pat-work"}


def test_a_call_about_no_repository_is_left_alone(proj, gh):
    ghmerge.set_account("acme", "pat-work")
    gh.calls.clear()
    got = ghmerge._gh("/fake/bin/gh", ["api", "user", "--jq", ".login"], 5)
    assert got.stdout.strip() == "pat-home"
    assert gh.calls == [["api", "user", "--jq", ".login"]]


def test_set_by_hand_with_orch_config(proj, run, gh):
    code, out, err = run("config", "set", "github.accounts", "Acme=pat-work")
    assert code == 0, out + err
    assert "as pat-work" in out
    assert ghmerge.accounts() == {"acme": "pat-work"}
    code, out, _ = run("config", "get", "github.accounts")
    assert code == 0 and "acme=pat-work" in out
    code, out, _ = run("config", "set", "github.accounts", "acme=")
    assert code == 0 and ghmerge.accounts() == {}
    code, out, err = run("config", "set", "github.accounts", "acme")
    assert code != 0


def test_older_gh_listing_the_active_account_second_still_tries_the_other(proj, gh):
    gh.json_status, gh.text_order = False, ["pat-work", "pat-home"]  # pat-home is active, listed second
    assert ghmerge._logins("/fake/bin/gh") == ["pat-home", "pat-work"]
    assert ghmerge.head_of(PR) == HEAD
    assert ghmerge.accounts() == {"acme": "pat-work"}


def test_merge_names_the_right_login_when_the_choice_cannot_be_saved(tk, run, gh, monkeypatch):
    root, tid = tk

    def refuse(*a):
        raise OSError("read-only")

    monkeypatch.setattr(config, "_write_private", refuse)
    assert _ask(run, tid)[0] == 0
    assert ghmerge.accounts() == {}
    got = ghmerge.merge(PR, HEAD)
    assert got["login"] == "pat-work"
    assert ("pr", "merge", "pat-work") in gh.who


def test_a_remembered_sign_in_with_a_dead_token_falls_back(proj, gh):
    ghmerge.set_account("acme", "pat-work")
    gh.bad = {"pat-work"}
    gh.logins.append("pat-ci")
    gh.sees = {"pat-work", "pat-ci"}
    TOKENS["pat-ci"] = "tok-ci"
    try:
        assert ghmerge.head_of(PR) == HEAD
        assert ghmerge.accounts() == {"acme": "pat-ci"}
    finally:
        TOKENS.pop("pat-ci")


def test_the_injected_token_is_pinned_to_github_com(proj, gh, monkeypatch):
    monkeypatch.setenv("GH_HOST", "ghe.example.com")
    env = ghmerge._login_env("/fake/bin/gh", "pat-work")
    assert env["GH_HOST"] == "github.com" and env["GH_TOKEN"] == "tok-work"


def test_only_a_person_sets_the_login(proj, run, gh):
    code, out, err = run("config", "set", "github.accounts", "acme=pat-work", "--by", "agent:x")
    assert code != 0 and "Only a person" in out + err
    assert ghmerge.accounts() == {}


def test_a_helper_token_read_never_uses_the_persons_logins(proj, gh, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "helper-token-value")
    ghmerge.set_account("acme", "pat-work")
    got = ghmerge._gh_plain("/fake/bin/gh", ["pr", "view", PR, "--json", "baseRefName"], 5)
    assert got.returncode != 0  # the helper's token cannot see it, and stays the one that asked
    assert not any(c[:2] in (["auth", "token"], ["auth", "status"]) for c in gh.calls)
