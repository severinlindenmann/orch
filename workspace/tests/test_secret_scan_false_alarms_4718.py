"""ORCH-4718: files that raised a false alarm in other workspaces (pictures and scripts not sent to the phone,
a `var KEY` in brand.js, a bold label for tokens, a video read as text), each with its real password that must
still be found. Secret-looking values are built at run time."""

import random
import struct

import pytest

from orch import phone_view, secretscan

RANDOM = "x9Kq7" + "2LmPz8" + "1TrWv"
PW = "hunter2" + "Kx9"


def _hits(text: str, name: str = "notes.md") -> list:
    return secretscan.scan_file(text.encode(), None, name=name)[0]


@pytest.mark.parametrize(
    "line",
    [
        "| **Tokens: 5.2M** | in and out |",
        "**Tokens:** 5.2M in, 1M out",
        "**Tokens:** 12 500",
        "Tokens: ~3,400",
        "**API key:** none",
        "**Password:** set by the person",
        "**Token:** `orch relay token`",
        "token: guide-full.png",
        "key: login-2026-full.png",
        "The page has `var KEY = 'orch-theme-v2'`",
    ],
)
def test_no_alarm_in_a_text(line):
    assert _hits(line) == [] and phone_view._scan_texts(line.encode(), "notes.md")[0] == "ok"


@pytest.mark.parametrize(
    "line",
    [
        f"**Password:** {PW}",
        f"__Password:__ {PW}",
        f"**Token:** {RANDOM}",
        f"**Tokens:** {RANDOM}",
        f"**Tokens: {RANDOM}**",
        "**Token:** " + "482913",
        f"token: {RANDOM}.png",
        "password: Xk9" + "mQ27z.png",
        "password: sunshine.html",
        "password: " + "sunny-beach-2024.png",
        "**Password:** " + "sunny-beach-2024.png",
        "passphrase = " + "'blue-river-7.pdf'",
        "DB_PASS=" + "summer-garden.txt",
        "session tokens: 9182" + "73645012",
        'password = "Summer-' + '2024"',
        f"var KEY = '{RANDOM}'",
        f"var PASSWORD = '{PW}'",
        f"const API_TOKEN = '{PW}'",
    ],
)
def test_a_real_value_in_a_text_is_found(line):
    assert _hits(line) and phone_view._scan_texts(line.encode(), "notes.md")[0] == "secret"


@pytest.mark.parametrize("value", ["orch-theme", "viki.theme.v2", "viki_brand_2026", "viki:brand:v1"])
def test_a_named_constant_in_a_script_is_no_key(value):
    code = f"var KEY='{value}';"
    assert _hits(code, "brand.js") == [] and phone_view._scan_texts(code.encode(), "brand.js")[0] == "ok"


@pytest.mark.parametrize(
    "line", ['password = "Summer-2024"', 'DB_PASS = "Welcome_2024"', 'secret = "admin:1234"']
)
def test_a_password_of_words_and_a_year_in_a_script_is_found(line):
    assert _hits(line, "app.py")


def test_scripts_reach_the_phone_and_their_passwords_do_not():
    code = "def cell(row, key=None):\n    key = row['name']\n    pin = find(3)\n    return key == 'total'\n"
    assert phone_view._scan_texts(code.encode(), "build-tabelle.py")[0] == "ok"
    for bad in (f'password = "{PW}"\n', f'KEY = "{RANDOM}"\n', "x = 'ghp_" + "A1b2C3d4E5" * 3 + "'\n"):
        assert phone_view._scan_texts((code + bad).encode(), "build-tabelle.py")[0] == "secret", bad


HEADS = {
    "a.mp4": struct.pack(">I", 24) + b"ftypisom\0\0\2\0isomiso2",
    "a.mov": struct.pack(">I", 20) + b"ftypqt  \0\0\2\0qt  ",
    "a.webm": b"\x1aE\xdf\xa3",
    "a.mp3": b"ID3\4\0\0\0\0\0\0",
    "a.avi": b"RIFF\0\0\1\0AVI ",
}


@pytest.mark.parametrize("name", HEADS)
def test_chance_letters_in_a_video_are_no_password_but_text_in_it_is(name):
    noise = random.Random(4).randbytes(60_000)
    chance = noise + b"\x00\n" + b"pw=" + b"Zx81q\n\x00" + noise  # what coded data spells by chance
    assert secretscan.scan_file(HEADS[name] + chance, None, name=name)[0] == []
    assert secretscan.scan_file(b"\x00\xff" + chance, None, name="a.bin")[0]  # any other binary: as before
    said = noise + b"\x00password=" + PW.encode() + b"\x00" + noise
    assert secretscan.scan_file(HEADS[name] + said, None, name=name)[0]
    token = noise + b"ghp_" + b"A1b2C3d4E5" * 3 + noise
    assert secretscan.scan_file(HEADS[name] + token, None, name=name)[0]


def test_a_picture_orch_cannot_decode_needs_a_run_of_text():
    noise = random.Random(5).randbytes(60_000)
    odd = b"\x89PNG\r\n\x1a\n" + noise
    assert not phone_view._has_secret(odd + b"\x00\npw=" + b"Zx81q\n\x00" + noise)
    assert phone_view._has_secret(odd + b"\x00password=" + PW.encode() + b"\x00" + noise)


def test_a_short_password_in_a_pictures_metadata_is_found():
    """Metadata is text (a PNG comment: keyword, NUL, words), never read as coded picture data."""
    assert phone_view._has_secret(b"Comment\x00pw=Zx81q")


@pytest.mark.parametrize("start", ["RIFF", "GIF89a", "1234ftyp"])
def test_a_text_that_starts_like_a_picture_is_read_as_text(start):
    assert phone_view._scan_texts(f"{start}\npw=Zx81q\n".encode(), "notes.txt")[0] == "secret"
