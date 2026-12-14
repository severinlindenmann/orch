"""ORCH-3718 (R5.2, R4.3): `orch secret scan` reads a packed file (zip, docx, gzip, tar) inside, with the
same readings as a relay send (secretscan.refuse_if_secret): one scan per file. Publish no longer reads
contents (ORCH-4021, owner). Tokens are built at run time, so the repo holds no token-shaped literal."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
import zipfile

import pytest

from orch import publish, secretscan
from orch.errors import Refused

AWS = "AKIA" + "ABCDEFGH12345678"
GHP = "ghp_" + "a1B2" * 9


def _docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f"<w:document><w:t>{text}</w:t></w:document>")
    return buf.getvalue()


def _tar(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        raw = text.encode()
        info = tarfile.TarInfo(name)
        info.size = len(raw)
        t.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


PACKED = {
    "report.docx": lambda: _docx(f"the key {AWS} here"),
    "logs.gz": lambda: gzip.compress(f"x {GHP}\n".encode()),
    "backup.tar.gz": lambda: gzip.compress(_tar("notes.txt", f"line one\n{GHP}\n")),
    "nested.zip.gz": lambda: gzip.compress(_docx(f"deep {AWS}")),  # a zip inside a gzip
}


@pytest.mark.parametrize("name", list(PACKED))
def test_the_relay_scan_refuses_each_packed_sample(name):
    """The baseline the other doors must match."""
    with pytest.raises(Refused, match="inside it"):
        secretscan.refuse_if_secret(PACKED[name](), "file", None, name=name)


def test_publish_does_not_read_inside_a_packed_file(proj, tmp_path):
    """ORCH-4021 (owner): publish checks names only, so a packed file is shared as it is."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<p>hi</p>")
    (site / "report.docx").write_bytes(PACKED["report.docx"]())
    assert publish.bundle(site, root=proj)


@pytest.fixture
def ws(proj, monkeypatch):
    from orch import addons

    base = addons.real_home() / ".orch-test"
    root = base / "ws"
    (root / ".orch").mkdir(parents=True)
    (base / "home").mkdir()
    monkeypatch.setenv("ORCH_HOME", str(base / "home"))
    monkeypatch.chdir(root)
    return root


@pytest.mark.parametrize("name", list(PACKED))
def test_orch_secret_scan_finds_a_secret_inside_a_packed_file(ws, run, name):
    f = ws / name
    f.write_bytes(PACKED[name]())
    code, out, err = run("secret", "scan", str(f), "--json")
    assert code == 2 and AWS not in out + err and GHP not in out + err
    answer = json.loads(out)
    assert answer["code"] == "refused" and answer["found"]
    assert answer.get("inside") and "in a file inside it" in answer["error"]
    code, out, _ = run("secret", "scan", str(f))
    assert code == 2 and "No secrets found." not in out


def test_orch_secret_scan_gzip_on_stdin(ws, run, monkeypatch):
    data = gzip.compress(f"x {GHP}".encode())
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data), encoding="latin-1"))
    code, out, _ = run("secret", "scan", "--json")
    assert code == 2 and json.loads(out)["found"][0]["kind"] == "github-token"


def test_orch_secret_scan_still_passes_a_clean_packed_file(ws, run):
    f = ws / "report.docx"
    f.write_bytes(_docx("quarterly numbers"))
    code, out, _ = run("secret", "scan", str(f))
    assert code == 0 and "No secrets found." in out
