"""Four secret-scan shapes found in daily use, each with vectors both ways (R5.2: precision costs no recall).

- ORCH-2710: a walk report line `- tmux sessions: <ticket ids>` was refused: ticket ids are no secret.
- ORCH-2806: a compiled program (whisper.cpp inside orch-transcription) was refused over its log strings: a
  printf conversion is where a value goes, not a value; one letter in a line of arithmetic is none either.
- ORCH-2531: `curl -H "Authorization: Reader <token>" x` passed as prose (three words after the label).
- ORCH-2559: `pass: <word> for root` at the start of a line passed as a test result.
Secret-looking values are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import pytest

from orch import phone_view, secretscan
from orch.errors import Refused

PW = "hunter2" + "xyz9"  # a made-up password
HEX20 = "3f9a8b7c6d" + "5e4f3a2b1c"  # 20 random hex characters, no known token prefix


def shape(text: str) -> bool:
    return bool(secretscan.find(text, None, strict=False, shape=True))


def plain(text: str) -> bool:
    return bool(secretscan.find(text, None, strict=False))


# ---------------------------------------------------------------- no secret: every door lets these through

HARMLESS = [
    # ORCH-2710: ticket ids after a label that is no password word
    "- tmux sessions: ORCH-2700, ORCH-2701",
    "tmux sessions: ORCH-2700",
    "sessions: ORCH-2700 and DM1-12.",
    "Sessions: ORCH-2700 ORCH-2701 ORCH-2702",
    "session=DM1-12 width=1280",
    # ORCH-6514: helper sessions are named by the ticket's own id; a walk's step list names them
    "sessions: t_c62wui",
    "- tmux sessions: t_80f3mm,t_ah5c1i; live (Working) one used: none",
    "sessions: t_e5urdq; live (Working) one used: t_e5urdq",
    "helper sessions: t_6vo1pw, ORCH-12 and t_wsr6sn.",
    "sessions: ORCH-12; live (Working) one used: none",
    # ORCH-2806: the log strings of whisper.cpp, as they sit in the compiled program
    "%s: n_tokens=%d > n_ctx=%d",
    "%s: too many resulting tokens: %d (max %d)",
    "%s: prompt tokens = %d, ctx = %d",
    "token = %6d, p = %6.3f",
    "token='%s'",
    'password=\\"%s\\"',
    "password: %s",
    "Enter password: '%s' (%d)",
    "api_key=%s&page=%d",
    "session: %lld, %zu",
    # ORCH-3084: what closes a format string after the conversion keeps it a conversion
    'printf("%s: n_tokens=%d\\n", fn);',
    'log("token=%s", t)',
    "(token=%s).",
    "token=%s;page=%d,size=%zu",
    "    const uint n_seq_tokens = T / B;",
    "key = k;",
    "latest[key] = m",
]


@pytest.mark.parametrize("line", HARMLESS)
def test_harmless_shapes_pass_every_door(tmp_path, line):
    assert not shape(line) and not plain(line), line
    assert phone_view.redact(line) == line
    secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")  # a relay text
    secretscan.refuse_if_secret_in(tmp_path, {"note": line}, "ticket", verb="saved", strict=True)
    secretscan.refuse_if_secret(line.encode(), "file steps.md", tmp_path, name="steps.md")


# ---------------------------------------------------------------- still a secret, right next to them

STILL_REFUSED = [
    # ticket ids: not after a password or one-time-code word, and nothing else on the line
    "password: ADMIN-2024",
    "pin: AB-1234",
    "otp: AB-123456",
    f"sessions: ORCH-2700 {PW}",
    f"sessions: ORCH-2700,ORCH-2701,{PW}",
    f"session=DM1-12{PW}",
    f"session=DM1-12 token={PW}",
    "session: orch-2700",  # only as orch writes them, in capitals
    # ORCH-6514: only a whole session id, only after "sessions", and no value behind it
    f"sessions: t_c62wui {PW}",
    f"sessions: t_c62wui,{PW}",
    f"sessions: t_c62wui; {PW}",
    f"sessions: t_c62wui; live {HEX20}",
    "sessions: t_c62wui; Sunshine",
    "sessions: t_c62wui; sunshine",
    "sessions: t_c62wui; correct horse battery staple",
    "sessions: t_c62wui; password: letmein",
    "sessions: ORCH-12; token: abcdefghijkl",
    "sessions: t_c62wui; live (Working) one used: sunshine",
    "sessions: t_c62wui; live (Working) one used: none sunshine",
    f"sessions: t_c62wui; token={PW}",
    f"sessions: t_c62wui{PW}",
    f"sessions: t_{HEX20}",
    "password: t_c62wui",
    "token: t_c62wui",
    "session: t_c62wui",
    "token: ABCDE-123456789",
    # printf: only the conversion itself, and after `:` nothing value-shaped behind it
    f"token = %s{PW}",
    f"token: %d {PW}",
    f"token: %d {HEX20}",
    f"token: %s/{PW}",
    "password=%2F%2Fabc",
    "password=%61bc9",
    "password: %s Sunshine",
    f"n_tokens=%d password={PW}",
    # ORCH-3084 (security review of #4029): after `=` a conversion, punctuation and more is one value
    f"password=%s-{PW}",
    f"password=%s.{PW}",
    f"token=%s-{HEX20}",
    f"token=%s;{HEX20}",
    f"password=%d!{PW}",
    f"password=%s){PW}",
    f'password=%s"{PW}',
    f"password=%s,{PW}",
    f"password=%s\\n{PW}",
    f"api_key=%s&{HEX20}",
    f"api_key=%s&page={HEX20}",
    f"token=%s/{PW}",
    f"password='%s'{PW}",
    f"password=%s\x01{PW}",  # a control character is no blank: the value goes on
    "password=%s-" + PW * 40,  # longer than the window the shape rule reads
    # one letter: not after a password word, and only in a line of arithmetic
    "pw: x",
    "pin = a",
    f"token = A {HEX20}",
    f"key = k + {PW}",
]


@pytest.mark.parametrize("line", STILL_REFUSED)
def test_a_value_next_to_them_is_still_refused(tmp_path, line):
    assert shape(line) and plain(line), line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(line.encode(), "file notes.txt", tmp_path, name="notes.txt")


# ---------------------------------------------------------------- ORCH-2806: the compiled program itself


def _program(*strings: str) -> bytes:
    """Bytes shaped like a compiled program: a Mach-O magic, binary noise, and its strings between NULs."""
    noise = bytes(range(256)) * 4
    return b"\xcf\xfa\xed\xfe" + noise + b"".join(s.encode() + b"\x00" + noise[:64] for s in strings)


WHISPER = [
    "%s: n_tokens=%d > n_ctx=%d\n",
    "%s: too many resulting tokens: %d (max %d)\n",
    "    const uint n_seq_tokens = T / B;\n",
    "%s: failed to decode with %d tokens\n",
]


def test_a_compiled_program_with_log_strings_is_sent(tmp_path):
    secretscan.refuse_if_secret(_program(*WHISPER), "file", tmp_path, name="orch-transcription")


@pytest.mark.parametrize(
    "planted",
    [
        f"password={PW}",
        f"api_key: {HEX20}",
        f"n_tokens=%d token={PW}",
        "ghp_" + "Ab1Cd2Ef3Gh4Ij5Kl6Mn7Op8Qr9St0",
    ],
)
def test_a_compiled_program_with_a_real_secret_is_refused(tmp_path, planted):
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(_program(*WHISPER, planted), "file", tmp_path, name="orch-transcription")


# ---------------------------------------------------------------- ORCH-2531: a scheme, then the token

SCHEME_LEAKS = [
    f'curl -H "Authorization: Reader {PW}" x',
    f'curl -H "Authorization: Reader {PW}" https://api.example.org/v1',
    f"Authorization: Reader {PW} for the api",
    f"Authorization: Token {HEX20} on prod server",
    f'curl -H "X-Api-Key: Reader {PW}" x',
    f"api_key: key {HEX20} for prod",
]
SCHEME_PROSE = [
    'curl -H "Authorization: Reader $READER_TOKEN" x',
    'curl -H "Authorization: Reader <token>" https://api.example.org/v1',
    "Authorization: Bearer token from the portal",
    "Authorization: Reader <token> for the api",
    "token: token is read from the file",
    "api_key: key rotates every week",
]


@pytest.mark.parametrize("line", SCHEME_LEAKS)
def test_a_token_after_a_scheme_and_before_more_words_is_refused(tmp_path, line):
    assert shape(line), line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(line.encode(), "file notes.md", tmp_path, name="notes.md")


@pytest.mark.parametrize("line", SCHEME_PROSE)
def test_a_scheme_before_a_reference_or_prose_passes(tmp_path, line):
    assert not shape(line), line
    secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")
    secretscan.refuse_if_secret(line.encode(), "file notes.md", tmp_path, name="notes.md")


# ---------------------------------------------------------------- ORCH-2559: `pass:` that starts its line

PASS_LEAKS = [
    "pass: Sunshine for root",
    "pass: summer for the admin account",
    "Pass: Sunshine for the staging box",
    "- pass: Sunshine for root",
    "  pass: Sunshine for root",
    '"pass: Sunshine for root"',
    "user: admin\npass: Sunshine for root",
]
PASS_RESULTS = [
    "PASS: link opens the page",
    "PASS: sign-in link opens the dashboard",
    "pass: 12 of 12 tests",
    "pass: 3 tests passed in 0.2s",
    "pass: 3/3 failed: 0",
    "pass: shown in the log once",  # a sentence after the label, as after `password:`
    "One pass: clean up by exact path, run the checks",
    "Next pass: merges after the cut, always with no send",
    "All 3 widths pass: 1280, 1920 and 390.",
    "# Pass: both runs green, no hits on the site",
    "ORCH-2017: Empty states pass: one next step on Skills",
]


@pytest.mark.parametrize("text", PASS_LEAKS)
def test_words_after_a_pass_label_at_line_start_are_refused_like_password(tmp_path, text):
    assert shape(text), text
    assert shape(text.replace("pass:", "password:").replace("Pass:", "Password:")), text  # the long label
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": text}, "message")
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(text.encode(), "file notes.md", tmp_path, name="notes.md")


@pytest.mark.parametrize("text", PASS_RESULTS)
def test_test_results_and_sentences_with_pass_keep_passing(tmp_path, text):
    assert not shape(text), text
    secretscan.refuse_if_secret_in(tmp_path, {"text": text}, "message")
    secretscan.refuse_if_secret(text.encode(), "file notes.md", tmp_path, name="notes.md")
