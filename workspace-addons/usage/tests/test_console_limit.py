"""ORCH-4316: a new Claude API key credit takes its monthly limit from the Anthropic Console workspace limit when an
Admin API key is saved. A fake Anthropic server on this computer answers the two read-only calls (shapes copied
from the API reference); no real call is ever made."""

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import jrun  # noqa: F401  (the usage tests' shared fixtures)
from test_gateway import _key_store_here

from orch_usage import apikey, console_limit, store
from orch_usage.cli import main

KEY = "sk-ant-api03-" + "q7W8e9" * 8  # made up
ADMIN = "sk-ant-admin01-" + "r4T5y6" * 8  # made up
WS = "wrkspc_01JwQvzr7rXLA5AGx3HKfFUJ"


def row(amount, ws=WS, period="monthly", type_="workspace", currency="USD"):
    scope = {"type": type_, "workspace_id": ws} if type_ == "workspace" else {"type": type_}
    return {
        "type": "spend_limit",
        "id": "spl_01RsTuVwXyZaBcDeFgHiJk",
        "amount": amount,
        "currency": currency,
        "period": period,
        "is_enabled": True,
        "auto_raise": None,
        "scope": scope,
        "created_at": "2026-11-01T10:00:00Z",
        "updated_at": "2026-11-01T10:00:00Z",
    }


class Fake:
    def __init__(self):
        self.models_status = 200
        self.workspace = WS
        self.limits_status = 200
        self.pages = [[row("15000")]]
        self.delay = 0.0
        self.redirect = False
        self.seen = []  # (path, headers)


@pytest.fixture
def fake(monkeypatch):
    f = Fake()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, data, extra=None):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            f.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
            if f.delay:
                time.sleep(f.delay)
            u = urlsplit(self.path)
            if f.redirect:
                self.send_response(302)
                self.send_header("location", "http://127.0.0.1:9/elsewhere")
                self.end_headers()
                return
            if u.path == "/v1/models":
                if f.models_status != 200:
                    return self._json(f.models_status, {"type": "error"})
                extra = {"anthropic-workspace-id": f.workspace} if f.workspace else {}
                return self._json(200, {"data": [], "has_more": False}, extra)
            if u.path == "/v1/organizations/spend_limits":
                if f.limits_status != 200:
                    return self._json(f.limits_status, {"type": "error"})
                q = parse_qs(u.query)
                i = int(q.get("page", ["0"])[0])
                nxt = str(i + 1) if i + 1 < len(f.pages) else None
                return self._json(200, {"data": f.pages[i], "next_page": nxt})
            self._json(404, {})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    monkeypatch.setenv(console_limit.BASE_ENV, f"http://127.0.0.1:{srv.server_address[1]}")
    yield f
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def here(ws, no_switcher, monkeypatch):
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)
    monkeypatch.setattr("orch.adapters.found_names", lambda root=None: ["claude"])
    _key_store_here(monkeypatch)
    return ws


def save_admin(root, value=ADMIN):
    from orch import keystore

    keystore.add(root, console_limit.ADMIN_KEY, "token", value)


def add(root, limit=None, provider="anthropic"):
    notes = []
    a = apikey.add(root, "human:test", label="Kunde A", provider=provider, key=KEY, limit=limit, notes=notes)
    a = dict(store.find(store.load(root)["accounts"], a["id"]))
    lims = [x for x in a["rule"]["limits"] if x.get("unit") == "$"]
    a["limit"] = lims[0]["value"] if lims else None
    return a, notes


def left_behind(root):
    """All text the credit left in Usage's files: accounts and history."""
    return json.dumps(store.load(root)) + json.dumps(store.history(root))


# ---- the limit is taken ---------------------------------------------------------------------------------------


def test_workspace_limit_is_taken(here, fake):
    save_admin(here)
    a, notes = add(here)
    assert a["limit"] == 150
    assert "$150" in notes[0] and "Anthropic Console" in notes[0]
    models, limits = fake.seen
    assert models[0].startswith("/v1/models") and models[1]["x-api-key"] == KEY
    q = parse_qs(urlsplit(limits[0]).query)
    assert q["workspace_id"] == [WS] and q["scope_type[]"] == ["workspace"]
    assert limits[1]["x-api-key"] == ADMIN and limits[1]["anthropic-beta"] == console_limit.BETA
    assert all(KEY not in p and ADMIN not in p for p, _ in fake.seen)  # keys never in a URL


def test_the_right_row_on_a_later_page(here, fake):
    fake.pages = [
        [
            row("90000", type_="organization"),
            row("50000", type_="usage_tier"),
            row("7000", ws="wrkspc_other"),
        ],
        [row("2500", period="weekly"), row("12345")],
    ]
    save_admin(here)
    a, _ = add(here)
    assert a["limit"] == 123.45


# ---- nothing is taken -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pages",
    [
        [
            [row("90000", type_="organization"), row("50000", type_="usage_tier")]
        ],  # no workspace row: no fallback
        [[row(None)]],
        [[row("0")]],
        [[row("12.5")]],
        [[row("-100")]],
        [[row("15000", currency="EUR")]],
        [[dict(row("15000"), is_enabled=False)]],
        [[]],
    ],
)
def test_no_usable_row_gives_no_limit(here, fake, pages):
    fake.pages = pages
    save_admin(here)
    a, notes = add(here)
    assert a["limit"] is None
    assert "No monthly limit" in notes[0] and "orch usage limit" in notes[0]


@pytest.mark.parametrize(
    "setup,reason",
    [
        (lambda f: setattr(f, "workspace", None), "no-limit"),
        (lambda f: setattr(f, "models_status", 401), "key-refused"),
        (lambda f: setattr(f, "models_status", 403), "key-refused"),
        (lambda f: setattr(f, "limits_status", 401), "admin-key-refused"),
        (lambda f: setattr(f, "limits_status", 403), "no-access"),
        (lambda f: setattr(f, "limits_status", 400), "no-access"),
        (lambda f: setattr(f, "limits_status", 500), "unreachable"),
        (lambda f: setattr(f, "redirect", True), "unreachable"),
    ],
)
def test_refusals_leave_no_limit_and_say_why(here, fake, setup, reason):
    setup(fake)
    save_admin(here)
    res = console_limit.read(here, KEY)
    assert res == console_limit.Result(None, reason)
    a, notes = add(here)
    assert a["limit"] is None and notes and console_limit.REASONS[reason] in notes[0]
    assert any(r.get("after") == reason for r in store.history(here))
    assert KEY not in left_behind(here) and ADMIN not in left_behind(here)


def test_redirect_is_not_followed(here, fake):
    fake.redirect = True
    save_admin(here)
    console_limit.read(here, KEY)
    assert len(fake.seen) == 1  # the first answer was a redirect; nothing went to the new place


def test_slow_answer_stops_within_the_budget(here, fake, monkeypatch):
    monkeypatch.setattr(console_limit, "BUDGET", 0.5)
    fake.delay = 2.0
    save_admin(here)
    t = time.monotonic()
    assert console_limit.read(here, KEY) == console_limit.Result(None, "unreachable")
    assert time.monotonic() - t < 1.8


def test_typed_limit_wins_and_no_call_is_made(here, fake):
    save_admin(here)
    a, notes = add(here, limit=40.0)
    assert a["limit"] == 40 and notes == [] and fake.seen == []


@pytest.mark.parametrize("admin", [None, "sk-ant-api03-notanadminkey", "sk-ant-admin01 with spaces"])
def test_no_or_wrong_admin_key_makes_no_call_and_says_nothing(here, fake, admin, monkeypatch):
    if admin and " " not in admin:
        save_admin(here, admin)
    elif admin:
        monkeypatch.setattr(console_limit, "_stored", lambda root: admin)
    a, notes = add(here)
    assert a["limit"] is None and notes == [] and fake.seen == []


def test_other_providers_are_never_asked(here, fake, monkeypatch):
    monkeypatch.setattr(apikey, "tool_for", lambda root, p: "claude")
    save_admin(here)
    a, notes = add(here, provider="openai")
    assert a["limit"] is None and notes == [] and fake.seen == []


@pytest.mark.parametrize(
    "base", ["http://example.com", "https://example.com", "https://api.anthropic.com.evil"]
)
def test_an_outside_address_is_refused(here, fake, monkeypatch, base):
    monkeypatch.setenv(console_limit.BASE_ENV, base)
    save_admin(here)
    assert console_limit.read(here, KEY) == console_limit.Result(None, "unreachable")
    assert fake.seen == []


def test_a_week_credit_is_never_given_a_month_limit(here, fake):
    save_admin(here)
    notes = []
    apikey.add(here, "human:test", label="Kunde A", provider="anthropic", key=KEY, period="week", notes=notes)
    assert notes == [] and fake.seen == []


def test_a_too_big_limit_is_not_taken(here, fake):
    fake.pages = [[row(str((store.LEFT_MAX + 1) * 100))]]
    save_admin(here)
    a, notes = add(here)
    assert a["limit"] is None and console_limit.REASONS["odd-limit"] in notes[0]


def test_a_broken_key_store_does_not_stop_the_add(here, fake, monkeypatch):
    def boom(root, name):
        raise RuntimeError("damaged")

    monkeypatch.setattr("orch.keystore.get_value", boom)
    a, notes = add(here)
    assert a["limit"] is None and notes == [] and fake.seen == []


# ---- the command and the page say it ----------------------------------------------------------------------------


def test_the_command_prints_the_line_and_never_a_key(here, fake, capsys, monkeypatch):
    save_admin(here)
    monkeypatch.setattr("sys.stdin", io.StringIO(KEY + "\n"))
    code = main(["--dir", str(here), "add", "Kunde A", "--provider", "anthropic", "--key", "-", "--json"])
    out = capsys.readouterr()
    assert code == 0, out.err
    data = json.loads(out.out)
    assert data["account"]["rule"]["limits"][0]["value"] == 150 and "Anthropic Console" in data["limit_note"]
    assert KEY not in out.out + out.err and ADMIN not in out.out + out.err


def test_a_typed_none_means_no_limit_and_makes_no_call(here, fake, capsys, monkeypatch):
    """`--limit none` is a typed answer: the Console is not asked and the credit has no limit."""
    save_admin(here)
    monkeypatch.setattr("sys.stdin", io.StringIO(KEY + "\n"))
    argv = [
        "--dir",
        str(here),
        "add",
        "Kunde A",
        "--provider",
        "anthropic",
        "--limit",
        "none",
        "--key",
        "-",
        "--json",
    ]
    assert main(argv) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["account"]["rule"]["limits"] == [] and "limit_note" not in data and fake.seen == []


def test_the_page_save_answers_the_line(here, fake):
    save_admin(here)
    form = json.dumps({"label": "Kunde A", "provider": "anthropic", "key": KEY, "limit": ""})
    out = apikey.save(here, "human:test", apikey.item(None), apikey.revision(here), form)
    assert out["added"] and "$150" in out["note"]
