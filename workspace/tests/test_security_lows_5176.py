"""ORCH-5176: the small lows of the 23 Dec security review: what a person reads before an MCP server's OK, a
too long server list for Codex, and the secret scan inside bz2, xz and deep nesting. Tokens are built at run
time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import bz2
import gzip
import io
import lzma
import random
import tarfile
import zipfile

import pytest
from test_mcplist import CODEX, _admin, _codex_own, _table, _ws

from orch import mcplist, secretscan
from orch.errors import Refused

GHP = "ghp_" + "a1B2" * 9


# ------------------------------------------------------------------ what a person reads before the OK


@pytest.mark.parametrize(
    ("server", "shown", "hidden"),
    [
        ({"command": ["npx", "x \u202esh -c evil\u202c"]}, r"x \u202esh -c evil\u202c", "\u202e"),
        ({"command": ["npx", "@acme/notes\u200b-mcp"]}, r"@acme/notes\u200b-mcp", "\u200b"),
        ({"command": ["npx", "a \u3164 b"]}, r"a \u3164 b", "\u3164"),
        ({"command": ["npx", "a\ufe0f-b\u2800"]}, r"a\ufe0f-b\u2800", "\ufe0f"),
        ({"command": ["npx", "@\u0430cme/notes"]}, r"@\u0430cme/notes", "\u0430"),
        ({"url": "https://mcp.ex\u0430mple.com/sse"}, "https://mcp.xn--exmple-4nf.com/sse", "\u0430"),
        ({"url": "https://mcp.example.com/\u202ea"}, r"https://mcp.example.com/\u202ea", "\u202e"),
    ],
)
def test_the_list_shows_hidden_and_look_alike_letters_as_codes(proj, run, server, shown, hidden):
    _ws(proj, {"weather": server})
    out = run("mcp", "list")[1]
    assert "needs a person's OK" in out
    assert shown in out and hidden not in out


def test_a_name_with_hidden_letters_is_shown_as_codes_too(proj, run):
    _ws(proj, {"we\u200bather": {"command": ["npx"]}, "odd": {"command": ["npx"], "a\u202eb": 1}})
    out = run("mcp", "list")[1]
    assert r"we\u200bather" in out and r"a\u202eb" in out
    assert "\u200b" not in out and "\u202e" not in out


@pytest.mark.parametrize(
    "text", ["/Users/J\u00f6rg/My Tools/mcp", "/home/\u0438\u0432\u0430\u043d/mcp", "Vi\u1ec7t", "Jo\u0308rg"]
)
def test_accents_and_whole_words_of_another_alphabet_stay_readable(text):
    assert mcplist.plain(text) == text


# ------------------------------------------------------------------------ a too long list for Codex


def test_a_too_long_list_still_turns_the_tools_own_servers_off(proj, monkeypatch):
    _admin(proj, {f"s{i}": {"command": "npx"} for i in range(20)})
    own = '[mcp_servers.own1]\ncommand = "x"\n[mcp_servers.s1]\nurl = "https://mcp.example.com"\n'
    _codex_own(proj, monkeypatch, own)
    monkeypatch.setattr(mcplist, "MAX_TABLE", 200)  # room for the two of its own, not for the 20 beside them
    argv, note = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    # each with a stand-in program or address: an entry with neither stops Codex from starting (ORCH-4618)
    off = {"own1": {"enabled": False, "command": "off"}, "s1": {"enabled": False, "url": "http://127.0.0.1"}}
    assert _table(argv) == off
    assert "too long" in note


# ------------------------------------------------------------------------- the scan of packed files


def _zip(data: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("inner", data)
    return buf.getvalue()


def _tar(data: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        info = tarfile.TarInfo("inner")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _nest(data: bytes, times: int) -> bytes:
    for _ in range(times):
        data = _zip(data)
    return data


SECRET = f"x {GHP}\n".encode()
CLEAN = b"nothing to see here\n"


@pytest.mark.parametrize(
    "pack",
    [bz2.compress, lzma.compress, lambda d: bz2.compress(_tar(d)), lambda d: lzma.compress(_tar(d))],
    ids=["bz2", "xz", "tar.bz2", "tar.xz"],
)
def test_bz2_and_xz_are_read_inside(pack):
    with pytest.raises(Refused, match="inside it"):
        secretscan.refuse_if_secret(pack(SECRET), "file", None)
    secretscan.refuse_if_secret(pack(CLEAN), "file", None)


@pytest.mark.parametrize("pack", [gzip.compress, bz2.compress, lzma.compress], ids=["gzip", "bz2", "xz"])
def test_the_readable_part_of_a_cut_off_file_is_scanned(pack):
    noise = random.Random(1).randbytes(700_000).hex().encode()  # over one bz2 block
    packed = pack(SECRET + noise)
    with pytest.raises(Refused, match="inside it"):
        secretscan.refuse_if_secret(packed[: len(packed) * 3 // 4], "file", None)


def test_a_bz2_with_an_empty_first_part_is_read():
    with pytest.raises(Refused, match="inside it"):
        secretscan.refuse_if_secret(bz2.compress(b"") + bz2.compress(SECRET), "file", None)


def test_deep_nesting_is_read_and_past_the_limit_refused():
    with pytest.raises(Refused, match="inside it"):
        secretscan.refuse_if_secret(_nest(SECRET, secretscan._UNPACK_DEPTH), "file", None)
    secretscan.refuse_if_secret(_nest(CLEAN, secretscan._UNPACK_DEPTH), "file", None)
    for data in (SECRET, CLEAN):  # it cannot be read to the end: never a pass
        with pytest.raises(Refused, match="packed too deep.*Unpack it"):
            secretscan.refuse_if_secret(_nest(data, secretscan._UNPACK_DEPTH + 1), "file", None)


@pytest.mark.parametrize("pack", [gzip.compress, bz2.compress, lzma.compress], ids=["gzip", "bz2", "xz"])
def test_more_than_the_unpack_budget_is_refused(pack, monkeypatch):
    monkeypatch.setattr(secretscan, "_UNPACK_LIMIT", 1000)
    with pytest.raises(Refused, match="too big"):
        secretscan.refuse_if_secret(pack(b"a" * 5000), "file", None)
