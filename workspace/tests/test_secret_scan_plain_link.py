"""ORCH-4078: `orch check done` refused a .tar.gz evidence file because a DESIGN.md inside held
`tokens: https://severin.io/branding/tokens.json`, a public link. A plain web address after a secret name says
where a value lives and is no value. Two readings flagged it: the value-shape rule in every file, and the
older label rule on the text runs of bytes that are no UTF-8 text (the tar itself). A link that carries a
password, a query or a random-looking path piece is still refused. Secret-looking values are built at run
time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import gzip
import io
import tarfile
import zipfile

import pytest

from orch import secretscan
from orch.errors import Refused

REPORTED = "tokens: https://severin.io/branding/tokens.json"
KEY = "xK3" + "q9Lm" + "Zr7Wv2" + "Tb8Np4Qs"  # made-up random-looking piece, 21 characters
PW = "Kx9" + "mQ2vLp8zR"  # made-up password


def _tar(name: str, body: bytes, gz: bool = True) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz" if gz else "w") as t:
        info = tarfile.TarInfo(name)
        info.size = len(body)
        t.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def _zip(name: str, body: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, body)
    return buf.getvalue()


def _hits(data: bytes, name: str) -> list[dict]:
    return secretscan.scan_file(data, None, name=name, strict=False)[0]


PLAIN_LINKS = [
    REPORTED,
    "token: https://severin.io/branding/tokens.json",
    "secret: https://docs.example.org/how-to/rotate-a-secret",
    "api_key: https://console.example.com/settings/api-keys",
    "password: http://wiki.example.net:8080/reset-password",
    'tokens = "https://severin.io/branding/tokens.json"',
    "- tokens: https://severin.io/branding/tokens.json",
]


@pytest.mark.parametrize("line", PLAIN_LINKS)
def test_plain_link_after_a_secret_name_passes_in_a_text(line):
    assert secretscan.find(line, None, strict=False, shape=True) == []
    assert _hits((line + "\n").encode(), "DESIGN.md") == []


@pytest.mark.parametrize("pack", ["tar.gz", "tar", "zip", "gz"])
def test_the_reported_archive_passes(pack):
    body = ("# Design\n\n" + REPORTED + "\n").encode()
    data = {
        "tar.gz": lambda: _tar("DESIGN.md", body),
        "tar": lambda: _tar("DESIGN.md", body, gz=False),
        "zip": lambda: _zip("DESIGN.md", body),
        "gz": lambda: gzip.compress(body),
    }[pack]()
    assert _hits(data, f"design.{pack}") == []
    secretscan.refuse_if_secret(data, "evidence file", None, verb="saved", name=f"design.{pack}")


STILL_SECRET = [
    f"token: https://bob:{PW}@git.example.com/r.git",  # a password in the address
    f"token: https://api.example.com/v1/items?token={KEY}",  # a query
    f"secret: https://hooks.example.com/services/{KEY}",  # a random-looking path piece
    f"api_key: https://api.example.com/{KEY}/feed",
    f"password: {PW}",  # no link at all
    f"token: {KEY}",
    # ORCH-4078 outside review: keys the first link rule let through
    "api_key: https://hooks.example.com/services/" + "aBcDeFgHiJkL" + "mNoPqRsTuVwXyZ",  # letters only
    "token: https://api.example.com/v1/" + "kqzwmxvb" + "nlptrychdsfg" + "/feed",  # small letters only
    "secret: https://api.example.com/hook/" + "xK3q9-Lm2Zr7" + "-Wv2Tb8-Np4Qs1",  # cut by dashes
    "token: https://x.example.com/h/" + "123e4567-e89b-12d3" + "-a456-426614174000",  # a uuid
    "token: https://" + KEY + ".tunnel.example.com",  # in the host
    "password: https://" + "hunter2",  # no dot: a word, no address
    "token: https://example.com/a;jsessionid=" + KEY,  # path parameter
    # ORCH-4078 security review: a value after the link
    "token: https://severin.io/branding/tokens.json " + KEY,
    "password: https://wiki.example.net/reset " + PW,
    "password: https://wiki.example.net/reset " + "hunter" + "2",  # a short password after the link
]


@pytest.mark.parametrize("line", STILL_SECRET)
def test_a_link_that_carries_a_value_is_still_found(line):
    assert secretscan.find(line, None, strict=False, shape=True)
    assert _hits((line + "\n").encode(), "notes.md")


@pytest.mark.parametrize("line", STILL_SECRET)
@pytest.mark.parametrize("gz", [True, False])
def test_a_secret_inside_a_tar_is_still_refused(line, gz):
    data = _tar("DESIGN.md", ("# Design\n" + REPORTED + "\n" + line + "\n").encode(), gz=gz)
    assert _hits(data, "design.tar.gz")
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(data, "evidence file", None, verb="saved", name="design.tar.gz")


@pytest.mark.parametrize("line", [f"password={PW}", f"api_key: {KEY}"])
def test_a_label_in_binary_bytes_is_still_found(line):
    """The text runs of bytes that are no UTF-8 text (#997) now read with the value-shape rule: a real value
    in a binary file is still one."""
    data = b"\x00\x01\x02binary\x00" + line.encode() + b"\x00\xff\xfe" * 20
    assert _hits(data, "blob.bin")


@pytest.mark.parametrize("line", ["password: string|" + PW, "token: " + "<" + PW + ">"])
def test_a_binary_that_is_no_container_keeps_the_stricter_label_rule(line):
    """ORCH-4078 security review: only a zip or tar (its files are read again as files) gets the value-shape
    rule on its raw bytes; any other binary (a database, a program) keeps the label rule as it was."""
    data = b"\x00\x01\x02binary\x00" + line.encode() + b"\x00\xff\xfe" * 20
    assert _hits(data, "blob.bin")


def test_the_reported_line_in_a_binary_that_is_no_container_is_still_flagged():
    """The narrow side of the fix, kept on purpose: outside a zip or tar the old label rule still reads it."""
    data = b"\x00\x01\x02binary\x00" + REPORTED.encode() + b"\x00\xff\xfe" * 20
    assert _hits(data, "blob.bin")


def test_prose_after_a_plain_link_passes():
    assert secretscan.find(REPORTED + " see the branding page", None, strict=False, shape=True) == []


@pytest.mark.parametrize(
    "fake",
    [
        b"\x00" * 257 + b"ustar" + b"\x00\xff" * 300,  # looks like a tar, is none
        b"PK\x03\x04" + b"\x00\xff" * 300,  # looks like a zip, is none
    ],
)
def test_a_file_that_only_looks_like_a_container_keeps_the_stricter_rule(fake):
    data = fake + b"\x00password: string|" + PW.encode() + b"\x00"
    assert _hits(data, "blob.bin")


def test_a_zip_comment_keeps_the_stricter_rule():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("DESIGN.md", REPORTED + "\n")
        z.comment = b"password: string|" + PW.encode()
    assert _hits(buf.getvalue(), "design.zip")


def _strict_line() -> bytes:
    return b"password: string|" + PW.encode()


@pytest.mark.parametrize("where", ["before", "after"])
def test_bytes_outside_the_files_of_a_zip_keep_the_stricter_rule(where):
    data = _zip("DESIGN.md", (REPORTED + "\n").encode())
    extra = b"\n" + _strict_line() + b"\n"
    assert _hits(extra + data if where == "before" else data + extra, "design.zip")


def test_bytes_after_the_files_of_a_tar_keep_the_stricter_rule():
    data = _tar("DESIGN.md", (REPORTED + "\n").encode(), gz=False) + b"\n" + _strict_line() + b"\n"
    assert _hits(data, "design.tar")


def test_a_zip_bomb_is_not_unpacked_to_judge_it():
    """The container check reads only the index: a member far over the budget is no container (and the
    unpack itself refuses it as before)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.txt", b"\x00" * (secretscan._UNPACK_LIMIT + 1))
    assert secretscan._is_container(buf.getvalue()) is False


@pytest.mark.parametrize("deflated", [False, True])
def test_a_plain_zip_and_tar_are_containers(deflated):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED if deflated else zipfile.ZIP_STORED) as z:
        z.writestr("a.md", "one\n")
        z.writestr("b/c.md", "two\n")
    assert secretscan._is_container(buf.getvalue())
    assert secretscan._is_container(_tar("DESIGN.md", b"x\n", gz=False))
