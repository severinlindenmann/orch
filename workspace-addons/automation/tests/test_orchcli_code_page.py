"""The core writes UTF-8 and reads `--texts-stdin` as UTF-8. Windows uses the computer's code page (cp1252) for
a child's pipes unless the call names an encoding: a ticket title with "ü" came back garbled, "Á" stopped the
read, and a copied ticket's texts reached the core as bytes it refused as "not valid JSON". The stand-in encodes
and decodes the way Windows does when no encoding is named."""

import json
import subprocess

from orch_automation import orchcli


def windows_run(seen: dict, said: str):
    def run(argv, **kw):
        enc, err = kw.get("encoding") or "cp1252", kw.get("errors") or "strict"
        if kw.get("input") is not None:
            seen["stdin"] = kw["input"].encode(enc, err)
        return subprocess.CompletedProcess(argv, 0, said.encode("utf-8").decode(enc, err), "")

    return run


def test_a_ticket_with_umlauts_is_read_as_written(tmp_path, monkeypatch):
    said = json.dumps({"id": "ORCH-1", "title": "Zürich Ánna"}, ensure_ascii=False)
    monkeypatch.setattr(orchcli, "_run", windows_run({}, said))
    assert orchcli.call(tmp_path, "ticket", "show", "ORCH-1", "--") == {
        "id": "ORCH-1",
        "title": "Zürich Ánna",
    }


def test_texts_for_the_core_leave_as_utf8(tmp_path, monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(orchcli, "_run", windows_run(seen, '{"id": "ORCH-2"}'))
    texts = json.dumps({"title": "Prüfung für Zürich"}, ensure_ascii=False)
    assert orchcli.call(tmp_path, "ticket", "new", "--texts-stdin", stdin=texts) == {"id": "ORCH-2"}
    assert json.loads(seen["stdin"].decode("utf-8")) == {"title": "Prüfung für Zürich"}


def test_a_start_answer_with_umlauts_is_read(tmp_path, monkeypatch):
    said = json.dumps({"error": "Zürich Ánna: nicht gefunden"}, ensure_ascii=False)
    kws: list = []

    def run(argv, **kw):
        kws.append(kw)
        return windows_run({}, said)(argv, **kw)

    monkeypatch.setattr(orchcli, "_run", run)
    orchcli.run_start(tmp_path, "ORCH-1")
    assert kws and all(k.get("encoding") == "utf-8" for k in kws)
