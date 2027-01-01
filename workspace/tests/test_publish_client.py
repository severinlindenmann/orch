import io
import json
import os
import re
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest
from conftest import turn_on
from fakes import WS

from orch import harness, net, publish
from orch.errors import Refused

VEC_DIR = Path(__file__).resolve().parents[2] / "contracts/vectors"
VEC = json.loads((VEC_DIR / "publish-blob-v1.json").read_text())


def connect(run, srv):
    return run("publish", "connect", srv.url, "--workspace", WS, "--token", srv.token)


def test_vector_decrypts_and_bad_cases_fail():
    good = VEC["good"]
    key = publish.b64u_decode(good["key_b64url"])
    blob = bytes.fromhex(good["blob_hex"])
    header, content = publish.decrypt(blob, key)
    assert header["size"] == len(content)
    for case in VEC["must_fail"]:
        try:
            publish.decrypt(bytes.fromhex(case["blob_hex"]), publish.b64u_decode(case["key_b64url"]))
        except Refused:
            continue
        raise AssertionError(case["name"])


def test_encrypt_matches_the_vector_byte_for_byte():
    good = VEC["good"]
    blob = bytes.fromhex(good["blob_hex"])
    key = publish.b64u_decode(good["key_b64url"])
    header, content = publish.decrypt(blob, key)
    again, _ = publish.encrypt(content, header["name"], header["type"], key=key, iv=blob[4:16])
    assert again == blob


def test_a_big_file_is_encrypted_piece_by_piece_and_can_be_sent_again():
    """ORCH-5204: the same blob as in one go, over the piece edges, and the same again for a retry."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    for size in (0, 1, publish.PIECE, 2 * publish.PIECE + 5):
        content = os.urandom(size)
        sealed = publish.Sealed(content, "Büro.bin", "application/octet-stream", note="hi")
        blob = b"".join(sealed)
        assert len(blob) == sealed.size and b"".join(sealed) == blob
        plain = sealed.head + content
        assert blob == b"OPF1" + sealed.iv + AESGCM(sealed.key).encrypt(sealed.iv, plain, b"OPF1")
        header, back = publish.decrypt(blob, sealed.key)
        assert back == content and header["note"] == "hi"


VEC2 = json.loads((VEC_DIR / "publish-blob-v2.json").read_text(encoding="utf-8"))


def test_the_vectors_in_pieces_open_and_bad_ones_are_refused():
    """ORCH-5321: crypto.md "Blob format v2"."""
    import hashlib

    for name in ("good", "good_with_note", "good_empty"):
        g = VEC2[name]
        header, content = publish.decrypt(bytes.fromhex(g["blob_hex"]), publish.b64u_decode(g["key_b64url"]))
        assert content.decode() == g["content_utf8"]
        assert json.dumps(header, ensure_ascii=False, separators=(",", ":")) == g["header_json"]
    for case in VEC2["must_fail"]:
        with pytest.raises(Refused):
            publish.decrypt(bytes.fromhex(case["blob_hex"]), publish.b64u_decode(case["key_b64url"]))
            raise AssertionError(case["name"])
    # the sender, given the vector's random numbers, makes the vector's blob
    t = VEC2["three_pieces"]
    content = bytes((7 * i + (i >> 8)) & 255 for i in range(t["size"]))
    rnd = iter([bytes.fromhex(VEC2["inner_key_hex"]), bytes.fromhex(VEC2["wrap_iv_hex"])])
    with pytest.MonkeyPatch.context() as m:
        m.setattr(publish.os, "urandom", lambda n: next(rnd))
        sealed = publish.SealedPieces(
            content, "three.bin", "application/octet-stream", publish.b64u_decode(t["key_b64url"])
        )
    blob = b"".join(sealed)
    assert len(blob) == sealed.size == t["blob_len"]
    assert hashlib.sha256(blob).hexdigest() == t["blob_sha256"]


def test_a_replaced_file_is_locked_with_a_fresh_key(proj, run, pub):
    """ORCH-5321: the link stays, but no key and number pair is ever used for two contents: a new inner key
    and a new number for it at every upload, also when the very same file is shared again."""
    connect(run, pub)

    def put(m, q, body):
        pub.files[m.group(1)] = body
        return 200, {"id": m.group(1), "url": f"{pub.url}/f/{m.group(1)}", "size": 10, "expires_at": None}

    pub.route("PUT", r"/v1/files/(f_[a-z0-9]+)", put)
    (proj / "a.txt").write_bytes(b"same bytes")
    first = json.loads(run("publish", "file", "a.txt", "--json")[1])
    key = publish.b64u_decode(first["link"].split("#k=")[1])
    blobs = [pub.files[first["id"]]]
    for text in (b"same bytes", b"other text"):
        (proj / "a.txt").write_bytes(text)
        again = json.loads(run("publish", "file", "a.txt", "--replace", first["id"], "--json")[1])
        assert again["link"] == first["link"]
        blobs.append(pub.files[first["id"]])
        assert publish.decrypt(blobs[-1], key)[1] == text
    gcm = publish.AESGCM(key)
    assert len({b[4:16] for b in blobs}) == 3  # the number the link's key is used with
    assert len({gcm.decrypt(b[4:16], b[16:64], b"OPF2") for b in blobs}) == 3  # the inner keys


def test_an_older_server_gets_the_older_format(proj, run, pub):
    """ORCH-5321: what the server says at this share counts, after an update and after a step back."""
    connect(run, pub)
    (proj / "a.txt").write_bytes(b"hello")

    def shared():
        return pub.files[json.loads(run("publish", "file", "a.txt", "--json")[1])["id"]][:4]

    assert shared() == b"OPF2"
    formats = pub.me.pop("file_formats")
    assert shared() == b"OPF1"
    pub.me["file_formats"] = formats
    assert shared() == b"OPF2"


def test_the_time_limit_of_an_upload_counts_per_piece_not_for_the_whole_file():
    """ORCH-5204: a slow line that keeps moving gets a big file through; one that stands still does not."""
    import socket
    import threading
    import time

    import pytest

    # A small receive buffer: macOS lets it grow to several MB. The client had then sent everything while the
    # server still read at 1 MB a step, and waited for the answer past its limit on a busy computer.
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024)
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    got = []

    def slow(stall):
        c, _ = srv.accept()
        with c:
            n = head = 0
            data = b""
            while b"\r\n\r\n" not in data:
                data += c.recv(4096)
            head = data.index(b"\r\n\r\n") + 4
            n = len(data) - head
            size = int(data.lower().split(b"content-length: ")[1].split(b"\r\n")[0])
            while n < size and not stall.is_set():
                # an even 1 MB a step: how much one recv gives differs between Linux and macOS
                step = min(size, n + (1 << 20))
                while n < step:
                    n += len(c.recv(step - n))
                time.sleep(0.1)
            if stall.is_set():
                stall.wait_done.wait(10)
                return
            got.append(n == size)
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

    body = publish.Sealed(bytes(24 * 1024 * 1024), "a.bin", "application/octet-stream")
    url = f"http://127.0.0.1:{srv.getsockname()[1]}/v1/files"
    ok = threading.Event()
    t = threading.Thread(target=slow, args=(ok,), daemon=True)
    t.start()
    begin = time.monotonic()
    assert net.call("POST", url, body=body, timeout=2, retry=False)[0] == 200
    assert time.monotonic() - begin > 2.2 and got == [True]  # longer than the limit in all
    stuck = threading.Event()
    stuck.wait_done = threading.Event()
    stuck.set()
    threading.Thread(target=slow, args=(stuck,), daemon=True).start()
    with pytest.raises(Refused):
        net.call("POST", url, body=body, timeout=0.6, retry=False)
    stuck.wait_done.set()
    srv.close()


def test_a_refusal_in_the_middle_of_a_big_upload_is_read():
    """ORCH-5204: "no room left" reaches the person, not "can't reach the server"."""
    import socket
    import threading

    srv = socket.create_server(("127.0.0.1", 0))
    msg = b'{"error":"quota_exceeded","message":"No room left. Delete some first."}'

    def refuse():
        c, _ = srv.accept()
        with c:
            c.recv(65536)
            c.sendall(b"HTTP/1.1 507 X\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(msg) + msg)
            c.shutdown(socket.SHUT_WR)
            c.settimeout(1)
            try:  # as Caddy does: a moment for the answer to arrive, then the line is cut
                for _ in range(20):
                    c.recv(65536)
            except OSError:
                pass

    threading.Thread(target=refuse, daemon=True).start()
    body = publish.Sealed(bytes(40 * 1024 * 1024), "a.bin", "application/octet-stream")
    with pytest.raises(Refused, match="No room left") as e:
        net.call("POST", f"http://127.0.0.1:{srv.getsockname()[1]}/v1/files", body=body, timeout=10)
    assert e.value.status == 507
    srv.close()


def test_an_answer_in_the_middle_of_a_piece_stops_the_upload_at_once():
    """Windows drops an unread answer when the server hangs up: once per 1 MB piece was too seldom to look."""
    import socket

    ours, server = socket.socketpair()
    sent = []

    class Line:
        fileno = staticmethod(ours.fileno)

        def sendall(self, data):
            sent.append(len(data))
            if len(sent) == 3:
                server.sendall(b"HTTP/1.1 507 X\r\n")

    with ours, server:
        c = net._EarlyHTTP("127.0.0.1")
        c.sock, c._sent = Line(), True
        c.send(bytes(1024 * 1024))
        c.send(bytes(1024 * 1024))
    assert sent == [64 * 1024] * 3


def test_connect_saves_token_and_installs_skill(proj, run, pub):
    code, out, _ = connect(run, pub)
    assert code == 0 and "Pilatus Workspace" in out
    cfg = json.loads((proj / ".orch/secrets/publish.json").read_text())
    assert {k: cfg[k] for k in ("url", "workspace", "token")} == {
        "url": pub.url,
        "workspace": WS,
        "token": pub.token,
    }
    assert set(cfg["rights"]) == {
        "files",
        "apps",
        "permanent",
        "public",
        "raw",
    }  # the skill lists what may be shared
    assert (proj / ".agents/skills/orch-publish/SKILL.md").is_file()
    assert "orch-publish" in (proj / ".orch/harness/AGENTS.orch.md").read_text()
    assert "secrets/" in (proj / ".orch/.gitignore").read_text() and not (proj / "AGENTS.md").exists()


def test_invite_adds_and_connects_a_second_folder(proj, run, pub, monkeypatch):
    from fakes import ADMIN_TOKEN, make_admin

    connect(run, pub)
    adm = make_admin(pub.token)
    monkeypatch.setenv("ORCH_PUBLISH_ADMIN_TOKEN", ADMIN_TOKEN)
    second = proj.parent / "second workspace"
    try:
        code, out, err = run(
            "publish", "invite", "Second", "--folder", str(second), "--admin-url", adm.url, "--json"
        )
        assert code == 0, err
        r = json.loads(out)
        assert r["id"] == WS and "token" not in r and pub.token not in out
        assert adm.made[0]["rights"] == {"files": True, "apps": True, "permanent": False, "public": False}
        assert json.loads((second / ".orch/secrets/publish.json").read_text())["token"] == pub.token
        assert adm.calls[0][2]["X-Orch-Admin"] == ADMIN_TOKEN
    finally:
        adm.stop()


def test_connect_wrong_token_is_refused_and_saves_nothing(proj, run, pub):
    code, _, err = run("publish", "connect", pub.url, "--workspace", WS, "--token", "orp_" + "Z" * 43)
    assert code == 2 and "wrong" in err
    assert not (proj / ".orch/secrets/publish.json").exists()


def test_not_connected(run, proj):
    turn_on(proj, "publish")
    code, _, err = run("publish", "whoami")
    assert code == 2 and "Publish isn't connected yet" in err and "orch publish connect --paste" in err


def test_file_share_roundtrip_and_link(proj, run, pub):
    connect(run, pub)
    f = proj / "report.txt"
    f.write_bytes(b"hello report")
    code, out, _ = run("publish", "file", str(f), "--days", "3", "--json")
    assert code == 0
    res = json.loads(out)
    assert res["link"].startswith(res["url"] + "#k=") and len(res["link"].split("#k=")[1]) == 43
    # the server only ever saw ciphertext, and the key opens it
    blob = pub.files[res["id"]]
    assert b"hello report" not in blob and blob[:4] == b"OPF2"
    header, content = publish.decrypt(blob, publish.b64u_decode(res["link"].split("#k=")[1]))
    assert (header["name"], header["size"], content) == ("report.txt", 12, b"hello report")
    assert any(c[1] == "/v1/files?days=3&size=12" for c in pub.calls)
    assert res["size"] == 12
    assert "12 B" in run("publish", "list")[1]
    assert json.loads((proj / ".orch/secrets/files/keys.json").read_text())[res["id"]]


def test_link_key_never_lands_in_a_ticket_or_a_run_record(proj, run, pub):
    """R5.1: the key stays in the link fragment. Recording the link on a ticket keeps `#k=…`, the CLI never
    echoes the key, and a run record hides it."""
    from orch import secretrun

    connect(run, pub)
    f = proj / "report.txt"
    f.write_bytes(b"hello report")
    link = json.loads(run("publish", "file", str(f), "--json")[1])["link"]
    key = link.split("#k=")[1]
    tid = json.loads(run("ticket", "new", "Share report", "--json")[1])["id"]
    run("check", "add", tid, "Share it")
    run("check", "add", tid, "Tell them")
    outs = [
        run("ref", "add", tid, link),
        run("ticket", "summary", tid, f"Shared at {link}"),
        run("check", "done", tid, "c1", "--url", link),
        run("check", "done", tid, "c2", "--note", f"sent {link} by mail"),
    ]
    assert all(code == 0 and key not in out + err for code, out, err in outs)
    kept = link.split("#k=")[0] + "#k=\u2026"
    text = (proj / ".orch/tickets" / f"{tid}.json").read_text("utf-8")
    assert key not in text and text.count(kept) >= 4
    leaks = [
        p
        for p in (proj / ".orch").rglob("*")
        if p.is_file() and "secrets" not in p.parts and key in p.read_text("utf-8", errors="ignore")
    ]
    assert leaks == []
    assert key not in secretrun.record_writer(proj).hider.hide_text(f"orch publish file -> {link}")


def test_encoded_link_keys_and_app_view_tokens_never_land_in_a_ticket(proj, run, pub):
    """ORCH-2208 (R5.1, R5.2): a link copied out of a mail arrives percent-encoded, a key is pasted with no
    link around it, and an app's view link carries its token: a ticket keeps none of them, the CLI echoes
    none."""
    from urllib.parse import quote

    from orch import tickets

    connect(run, pub)
    f = proj / "report.txt"
    f.write_bytes(b"hello report")
    link = json.loads(run("publish", "file", str(f), "--json")[1])["link"]
    address, key = link.split("#k=")
    once = address + quote("#k=", safe="") + key  # %23k%3D<key>
    twice = address + quote(quote("#k=", safe=""), safe="") + key  # %2523k%253D<key>
    half = address + "%23k=" + key
    lower = address + "%23k%3d" + key
    token = "apv_" + "Zq3" * 7 + "x"  # the shape publish gives an app's view link (22 characters)
    (proj / ".orch/secrets/apps").mkdir(parents=True, exist_ok=True)
    (proj / ".orch/secrets/apps/view-tokens.json").write_text(json.dumps({"shop": token}), "utf-8")
    app = f"{pub.url}/a/shop/?token={token}"
    foreign = "apv_" + "Hh7" * 7 + "y"  # another workspace's app link: this workspace never stored it
    tid = json.loads(run("ticket", "new", "Share report", "--json")[1])["id"]
    for n in range(1, 6):
        run("check", "add", tid, f"Step {n}")
    outs = [
        run("ref", "add", tid, once),
        run("ticket", "summary", tid, f"Shared at {twice}"),
        run("check", "done", tid, "c1", "--note", f"sent {lower} by mail"),
        run("check", "done", tid, "c2", "--note", f"the key is {key} if the link breaks"),
        run("check", "done", tid, "c3", "--note", f"or {half}"),
        run("ticket", "show", tid),
        run("ticket", "show", tid, "--json"),
    ]
    # a view token is an orch token: the secret scan refuses it at the door and never repeats it
    refused = [
        run("check", "done", tid, "c4", "--note", f"app at {app}"),
        run(
            "check", "done", tid, "c5", "--note", f"their app: https://pub.example.org/a/crm/?token={foreign}"
        ),
        run("ticket", "summary", tid, f"app at {app}"),
    ]
    for n, (code, out, err) in enumerate(outs + refused):
        assert code == (0 if n < len(outs) else 2), (n, out, err)
        assert not any(v in out + err for v in (key, token, foreign)), (n, out, err)
    text = (proj / ".orch/tickets" / f"{tid}.json").read_text("utf-8")
    assert not any(v in text for v in (key, token, foreign))
    assert text.count(address + tickets.LINK_KEY_KEPT) >= 4  # every encoded form keeps the address, as `#k=…`
    # a write that never passed the scan (a ticket from another workspace, a hand-made file) is stripped too
    t = tickets.load(proj, tid)
    t["summary"] = f"app at {app}, theirs at /a/crm/?token={foreign}, key {key}"
    tickets.write(proj, t)
    text = (proj / ".orch/tickets" / f"{tid}.json").read_text("utf-8")
    assert not any(v in text for v in (key, token, foreign))
    assert (
        f"{pub.url}/a/shop/?token={tickets.LINK_SECRET_KEPT}, theirs at /a/crm/?token="
        f"{tickets.LINK_SECRET_KEPT}" in text
    )
    leaks = [
        p
        for p in (proj / ".orch").rglob("*")
        if p.is_file()
        and "secrets" not in p.parts
        and any(v in p.read_text("utf-8", errors="ignore") for v in (key, token, foreign))
    ]
    assert leaks == []


def test_connect_asks_for_a_description_only_when_there_is_none(proj, run, pub):
    """ORCH-2167: 'Next: describe this workspace' only while it has no description."""
    pub.me["description"] = "Shares the weekly reports"
    code, out, _ = connect(run, pub)
    assert code == 0 and "Next: share a file: orch publish file <path>" in out and "describe this" not in out
    pub.me["description"] = ""
    assert "Next: describe this workspace: orch publish profile" in connect(run, pub)[1]


def test_link_strip_leaves_other_text_alone():
    """The strip is narrow: a short `#k=`, a plain percent character and words with `apv_` stay as written."""
    from orch import tickets

    kept = {"a": "50% of #k=short and %23 alone", "b": ["apv_short", "k=AAAAAAAAAAAAAAAAAAAAAAAA"], "c": 3}
    assert tickets.drop_link_keys(json.loads(json.dumps(kept))) == kept


BVEC = json.loads((VEC_DIR / "publish-bundle-v1.json").read_text())


def _unbundle(raw: bytes) -> dict:
    import struct

    (m,) = struct.unpack(">I", raw[:4])
    idx, pos, out = json.loads(raw[4 : 4 + m]), 4 + m, {}
    for f in idx["files"]:
        out[f["path"]] = raw[pos : pos + f["size"]]
        pos += f["size"]
    assert pos == len(raw) and idx["entry"] in out and idx["v"] == 1
    return out


def test_folder_share_packs_a_bundle_matching_the_vector(proj, run, pub):
    connect(run, pub)
    site = proj / "site"
    for f in BVEC["good"]["files"]:
        (site / f["path"]).parent.mkdir(parents=True, exist_ok=True)
        (site / f["path"]).write_text(f["content_utf8"])
    (site / ".env").write_text("SECRET=1")
    (site / "node_modules").mkdir()
    (site / "node_modules/x.js").write_text("x")
    code, out, _ = run("publish", "file", "site", "--json")
    assert code == 0, out
    res = json.loads(out)
    header, content = publish.decrypt(pub.files[res["id"]], publish.b64u_decode(res["link"].split("#k=")[1]))
    assert (header["name"], header["type"], res["name"]) == ("site", publish.BUNDLE_TYPE, "site")
    want = _unbundle(bytes.fromhex(BVEC["good"]["bundle_hex"]))
    assert _unbundle(content) == want


def test_folder_without_index_html_opens_first_page(proj, run, pub):
    connect(run, pub)
    g = BVEC["good_no_index"]
    for f in g["files"]:
        (proj / "nest" / f["path"]).parent.mkdir(parents=True, exist_ok=True)
        (proj / "nest" / f["path"]).write_text(f["content_utf8"])
    res = json.loads(run("publish", "file", "nest", "--json")[1])
    _, content = publish.decrypt(pub.files[res["id"]], publish.b64u_decode(res["link"].split("#k=")[1]))
    (m,) = __import__("struct").unpack(">I", content[:4])
    assert json.loads(content[4 : 4 + m])["entry"] == g["entry"] == "webpage/about.html"
    assert _unbundle(content) == _unbundle(bytes.fromhex(g["bundle_hex"]))


def test_folder_share_leaves_out_secret_looking_files_and_lists_names(proj, run, pub):
    connect(run, pub)
    site = proj / "site"
    (site / "keys").mkdir(parents=True)
    (site / "index.html").write_text("<h1>hi</h1>")
    for n in (
        "keys/server.pem",
        "id_rsa",
        "id_ed25519.pub",
        "credentials-prod.json",
        "api.key",
        "secrets.toml",
        "key.pem",
    ):
        (site / n).write_text("SECRET")
    code, out, _ = run("publish", "file", "site")
    assert code == 0, out
    assert "Files: index.html" in out and "Left out (look like secrets):" in out and "keys/server.pem" in out
    res = json.loads(run("publish", "file", "site", "--json")[1])
    assert res["files"] == ["index.html"] and len(res["skipped"]) == 7
    _, content = publish.decrypt(pub.files[res["id"]], publish.b64u_decode(res["link"].split("#k=")[1]))
    assert b"SECRET" not in content


def test_folder_names_the_viewer_rejects_are_refused_before_upload(proj, run, pub):
    connect(run, pub)
    site = proj / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>hi</h1>")
    if os.sep == "/":  # a \\ in a file name is only possible on Linux/macOS
        (site / "a\\b.css").write_text("x")
        assert "Rename" in run("publish", "file", "site")[2]
        (site / "a\\b.css").unlink()
        deep = site / "/".join(["d" * 60] * 4)  # Windows paths stop at 260 characters
        deep.mkdir(parents=True)
        (deep / "long-name.css").write_text("x")
        assert "255 characters" in run("publish", "file", "site")[2]
    assert not pub.files
    for bad in ("a\\b.css", "x/../y.css", "d" * 256, "bad\udcff.css"):
        with pytest.raises(Refused, match="Rename"):
            publish._bundle_path(bad)


def test_folder_without_index_html_is_refused(proj, run, pub):
    connect(run, pub)
    (proj / "notes").mkdir()
    (proj / "notes/a.txt").write_text("a")
    assert ".html page" in run("publish", "file", "notes")[2]
    assert not pub.files


def test_file_permanent_refused_without_right(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("x")
    code, _, err = run("publish", "file", "a.txt", "--permanent")
    assert code == 2 and "permanent" in err


def test_days_and_permanent_conflict(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("x")
    assert run("publish", "file", "a.txt", "--days", "0")[0] == 2
    assert run("publish", "file", "a.txt", "--days", "3", "--permanent")[0] == 2


def test_list_shows_the_whole_link_of_a_shared_file_again(proj, run, pub):
    """ORCH-6244: sharing prints the link once; the list gives it again, the page view never does."""
    connect(run, pub)
    (proj / "a.txt").write_text("x")
    link = json.loads(run("publish", "file", "a.txt", "--json")[1])["link"]
    assert "#k=" in link and link in run("publish", "list")[1]
    assert [f["link"] for f in publish.list_all(proj, quick=True)["files"]] == [link]
    assert "#k=" not in run("publish", "view", "--json")[1]


def test_list_and_delete_file(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("x")
    fid = json.loads(run("publish", "file", "a.txt", "--json")[1])["id"]
    code, out, _ = run("publish", "list")
    assert fid in out and "a.txt" in out and "key saved" not in out
    assert run("publish", "delete", fid)[0] == 0
    assert run("publish", "list")[1].strip().startswith("Nothing shared yet")


def make_app(proj, public="false", extra=None):
    d = proj / "myapp"
    d.mkdir()
    head = 'name = "weekly-report"\nstack = "static"\n'
    (d / "app.toml").write_text(extra if extra is not None else head + f"public = {public}\n")
    (d / "index.html").write_text("<h1>hi</h1>")
    (d / ".git").mkdir()
    (d / ".git" / "config").write_text("secret")
    return d


def test_app_deploy_private_with_view_token(proj, run, pub):
    connect(run, pub)
    make_app(proj)
    code, out, _ = run("publish", "app", "myapp", "--days", "2")
    assert code == 0 and "?token=apv_" in out
    app = pub.apps["weekly-report"]
    names = tarfile.open(fileobj=io.BytesIO(app["tar"])).getnames()
    assert sorted(names) == ["app.toml", "index.html"]  # .git is left out
    assert app["query"] == {"days": ["2"]}


def sent_manifest(pub):
    tar = tarfile.open(fileobj=io.BytesIO(pub.apps["weekly-report"]["tar"]))
    return tar.extractfile("app.toml").read().decode()


def test_app_flags_rewrite_manifest(proj, run, pub):
    connect(run, pub)
    make_app(proj)  # legacy `public = false`
    code, out, _ = run("publish", "app", "myapp", "--public", "--no-auth", "--permanent")
    m = sent_manifest(pub)
    assert 'reach = "public"' in m and "auth = false" in m and "public =" not in m.replace("reach", "")
    assert "public, open" in out and "?token" not in out
    assert pub.apps["weekly-report"]["query"] == {"permanent": ["1"]}
    run("publish", "app", "myapp", "--private", "--auth")
    m = sent_manifest(pub)
    assert 'reach = "private"' in m and "auth = true" in m and m.count("auth") == 1


def test_app_flag_replaces_existing_lines(proj, run, pub):
    connect(run, pub)
    make_app(proj, extra='name = "weekly-report"\nstack = "static"\nreach = "public"\nauth = true\n')
    run("publish", "app", "myapp", "--private", "--no-auth")
    m = sent_manifest(pub)
    assert m.count("reach") == 1 and 'reach = "private"' in m and "auth = false" in m and m.count("auth") == 1
    run("publish", "app", "myapp")  # no flag: the file is sent unchanged
    assert sent_manifest(pub).count("auth = true") == 1


def test_app_flags_are_exclusive(proj, run, pub):
    connect(run, pub)
    make_app(proj)
    for flags in (("--public", "--private"), ("--auth", "--no-auth")):
        with pytest.raises(SystemExit) as e:
            run("publish", "app", "myapp", *flags)
        assert e.value.code == 2


def test_deploy_auth_precedence(tmp_path):
    f = tmp_path
    for text, want in [
        ("auth = false\npublic = true\n", False),  # auth wins over legacy public
        ("public = true\n", False),
        ("public = false\n", True),
        ("", True),
        ("auth = true\n", True),
    ]:
        assert publish.manifest_auth(tomllib.loads(text)) is want, text
    # an override beats the manifest
    (f / "app.toml").write_text('name = "my-app"\nstack = "static"\nauth = true\n')
    sent = {}

    def fake_api(root, method, path, body=None, **kw):
        sent["body"] = body
        return {"name": "x", "url": "https://h/a/x", "status": "running", "expires_at": None}

    import orch.publish as p

    orig = p._api
    p._api = fake_api
    try:
        r = p.deploy(tmp_path, f, None, False, None, False, False)
    finally:
        p._api = orig
    assert r["auth"] is False and r["link"] == "https://h/a/x"


STABLE = "http://pub.internal/a/gps/~" + "0123456789abcdef" * 2 + "/"


def test_an_open_private_network_app_shows_its_stable_address(proj, run, pub, monkeypatch):
    """ORCH-2638: deploy, list (also from this computer's record when publish is away) and settings show the
    stable ~<cap> address of an open private-network app, the one phones and scripts need; other apps keep
    their address or private link."""
    connect(run, pub)
    rows = [
        {
            "name": "gps",
            "reach": "private",
            "auth": False,
            "public": True,
            "status": "running",
            "url": "http://pub.internal/a/gps",
            "stable_url": STABLE,
            "expires_at": None,
        },
        {
            "name": "web",
            "reach": "public",
            "auth": False,
            "public": True,
            "status": "running",
            "url": "https://pub.test/a/web",
            "stable_url": None,
            "expires_at": None,
        },
    ]
    down = {"on": False}

    def api(root, method, path, body=None, **kw):
        if path.startswith("/v1/files"):
            if down["on"]:
                raise Refused("Publish can't be reached (timed out).")
            return {"items": [], "next": None}
        if path == "/v1/apps":
            return {"items": [dict(r) for r in rows], "next": None}
        if method == "PUT":
            return {
                "name": "gps",
                "url": rows[0]["url"],
                "stable_url": STABLE,
                "status": "running",
                "expires_at": None,
                "view_token": None,
            }
        if method == "PATCH":
            return {**rows[0], "view_token": None}
        raise AssertionError(path)

    monkeypatch.setattr(publish, "_api", api)
    folder = proj / "gps"
    folder.mkdir()
    (folder / "app.toml").write_text('name = "gps"\nstack = "static"\nreach = "private"\nauth = false\n')
    (folder / "index.html").write_text("<h1>hi</h1>")
    code, out, _ = run("publish", "app", "gps")
    assert code == 0 and STABLE in out
    code, out, _ = run("publish", "list")
    assert code == 0 and STABLE in out and "https://pub.test/a/web\n" in out + "\n"
    links = {a["name"]: a.get("link") or a["url"] for a in publish.list_all(proj)["apps"]}
    assert links == {"gps": STABLE, "web": "https://pub.test/a/web"}
    down["on"] = True
    monkeypatch.setattr(publish, "unreachable", lambda e: True)
    kept = {a["name"]: a.get("link") for a in publish.list_all(proj, quick=True)["apps"]}
    assert kept["gps"] == STABLE
    assert publish.app_settings(proj, "gps", None, False, None, False, False)["link"] == STABLE


@pytest.mark.parametrize(
    ("fields", "words"),
    [
        ({"reach": "public", "auth": True}, "public, needs link"),
        ({"reach": "public", "auth": False}, "public, open"),
        ({"reach": "private", "auth": True}, "private network, needs link"),
        ({"reach": "private", "auth": False}, "private network, open"),
        ({"public": True}, "public, open"),  # older server: no reach, no auth
        ({"public": False}, "public, needs link"),
    ],
)
def test_list_wording(proj, run, pub, fields, words):
    connect(run, pub)
    make_app(proj)
    run("publish", "app", "myapp")
    pub.apps["weekly-report"]["extra"] = fields
    if "public" not in fields:
        fields["public"] = not fields["auth"]  # the server sends `public` as well
    code, out, _ = run("publish", "list")
    assert f"running, {words}," in out


def test_list_says_what_an_app_keeps_in_s3_only_when_the_server_does(proj, run, pub):
    """ORCH-4026: a server that keeps big files in S3 sends `storage` per app; without it nothing changes."""
    connect(run, pub)
    make_app(proj)
    run("publish", "app", "myapp")
    code, out, _ = run("publish", "list")
    assert code == 0 and "in S3" not in out
    pub.apps["weekly-report"].setdefault("extra", {})["storage"] = {
        "local_files": 3,
        "local_bytes": 2048,
        "s3_files": 2,
        "s3_bytes": 50 * 1024 * 1024,
        "s3": True,
    }
    code, out, _ = run("publish", "list")
    assert code == 0 and "files: 3 on publish" in out and "2 in S3" in out


def test_app_manifest_errors(proj, run, pub):
    connect(run, pub)
    (proj / "x").mkdir()
    assert "no app.toml" in run("publish", "app", "x")[2]
    (proj / "x" / "app.toml").write_text('name = "BAD"\nstack = "static"\n')
    assert run("publish", "app", "x")[0] == 2
    (proj / "x" / "app.toml").write_text('name = "ok-app"\nstack = "python"\n')
    assert "start and health" in run("publish", "app", "x")[2]


def test_app_failed_test_shows_output(proj, run, pub):
    connect(run, pub)
    make_app(proj)
    pub.fail_test = True
    code, _, err = run("publish", "app", "myapp")
    assert code == 2 and "test failed" in err and "FAILED x" in err


def test_app_restart_stop_delete(proj, run, pub):
    connect(run, pub)
    make_app(proj)
    run("publish", "app", "myapp")
    assert "stopped" in run("publish", "stop", "weekly-report")[1]
    assert "running" in run("publish", "restart", "weekly-report")[1]
    assert "weekly-report" in run("publish", "list")[1]
    assert run("publish", "delete", "weekly-report")[0] == 0
    assert "weekly-report" not in pub.apps


def test_a_restart_that_did_not_start_the_app_says_so_with_the_next_step(proj, run, pub, monkeypatch):
    """ORCH-5665: the server answers a restart with status "failed" when the app does not pass its health
    check. The line says it did not start and what to do (R8.4), never only 'is now failed'."""
    connect(run, pub)
    make_app(proj)
    run("publish", "app", "myapp")
    monkeypatch.setattr(
        publish, "app_action", lambda root, name, verb: {"name": "weekly-report", "status": "failed"}
    )
    code, out, _ = run("publish", "restart", "weekly-report")
    assert code == 0
    assert "weekly-report did not start and is down now" in out and "is now failed" not in out
    assert "orch publish env list weekly-report" in out and "orch publish restart weekly-report" in out
    assert "Its log shows when you deploy it again" in out
    assert "did not start" not in run("publish", "stop", "weekly-report")[1]


def test_file_too_big_is_refused_locally(proj, run, pub, monkeypatch):
    pub.me = {k: v for k, v in pub.me.items() if k != "max_file_mb"}  # a server that names no limit
    connect(run, pub)
    monkeypatch.setattr(publish, "MAX_FILE", 5)
    (proj / "a.txt").write_text("123456")
    assert "is bigger than" in run("publish", "file", "a.txt")[2]
    assert not pub.files


def test_the_file_limit_follows_the_server(proj, run, pub):
    """ORCH-5077: a limit raised or lowered on the server counts for the next share, with no new orch."""
    connect(run, pub)
    (proj / "big.bin").write_bytes(b"x" * (3 * 1024 * 1024))
    pub.me = {**pub.me, "max_file_mb": 2}
    run("publish", "whoami")
    assert "bigger than 2 MB" in run("publish", "file", "big.bin")[2] and not pub.files
    pub.me = {**pub.me, "max_file_mb": 500}
    assert run("publish", "file", "big.bin")[0] == 0 and len(pub.files) == 1


def test_pack_skips_dot_entries_and_refuses_workspace_root(tmp_path):
    import io
    import tarfile

    import pytest

    from orch import publish
    from orch.errors import Refused

    app = tmp_path / "app"
    (app / ".orch/secrets").mkdir(parents=True)
    (app / ".claude").mkdir()
    (app / "app.toml").write_text('stack = "static"\n')
    (app / "index.html").write_text("hi")
    (app / ".env.local").write_text("SECRET=1")
    (app / ".claude/x").write_text("x")
    for key in ("key.pem", "id_rsa", "credentials.json", "secrets.toml"):  # ORCH-4021: key files stay out
        (app / key).write_text("x")
    with pytest.raises(Refused, match="workspace root"):
        publish.pack(app, None)
    import shutil

    shutil.rmtree(app / ".orch")
    names = tarfile.open(fileobj=io.BytesIO(publish.pack(app, None))).getnames()
    assert sorted(names) == ["app.toml", "index.html"]


def own_sleeps(monkeypatch):
    """Record the sleeps of this test's thread only. net.time is the time module itself: a background
    thread of an earlier test in the same worker (one sleeping 60 s) would land in the list too (winvm,
    ORCH-1800), so other threads keep sleeping for real."""
    import threading
    import time

    from orch import net

    me, real, sleeps = threading.current_thread(), time.sleep, []

    def sleep(s):
        if threading.current_thread() is me:
            sleeps.append(s)
        else:
            real(s)

    monkeypatch.setattr(net.time, "sleep", sleep)
    return sleeps


def test_net_retries_connection_failures_only(monkeypatch):
    import urllib.error

    from orch import net
    from orch.errors import Refused

    tries = []
    sleeps = own_sleeps(monkeypatch)

    def refused(req, timeout, **kw):
        tries.append(1)
        raise urllib.error.URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr(net.urllib.request, "urlopen", refused)
    try:
        net.call("POST", "http://x.test/a", body={"a": 1})
        raise AssertionError("expected Refused")
    except Refused as e:
        assert "reach" in str(e)
    assert len(tries) == 4 and sleeps == [1, 2, 4]

    tries.clear()
    sleeps.clear()

    def answered(req, timeout, **kw):
        tries.append(1)
        raise urllib.error.HTTPError("http://x.test/a", 500, "err", {}, None)

    monkeypatch.setattr(net.urllib.request, "urlopen", answered)
    try:
        net.call("POST", "http://x.test/a", body={"a": 1})
    except (Refused, Exception):
        pass
    assert len(tries) == 1 and sleeps == []


def test_net_tries_a_stalled_request_once_more_at_most(monkeypatch):
    """A server that takes the connection and never answers: each try waits the whole time limit, so four
    tries held `orch relay send` for minutes. One more try after a stall, then the message stays queued."""
    from orch import net
    from orch.errors import Refused

    tries = []
    sleeps = own_sleeps(monkeypatch)

    def stalls(req, timeout, **kw):
        tries.append(1)
        raise TimeoutError("timed out")

    monkeypatch.setattr(net.urllib.request, "urlopen", stalls)
    with pytest.raises(Refused, match="reach"):
        net.call("POST", "http://x.test/v1/messages", body={"a": 1}, timeout=1)
    assert len(tries) == 2 and sleeps == [1]


def test_net_one_wait_per_host_skips_a_silent_host_only(monkeypatch):
    import urllib.error

    from orch import net
    from orch.errors import Refused

    tries = []
    own_sleeps(monkeypatch)

    def refused(req, timeout, **kw):
        tries.append(req.host)
        raise urllib.error.URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr(net.urllib.request, "urlopen", refused)
    with net.one_wait_per_host():
        for url in ("http://a.test/x", "http://a.test/y", "http://b.test/x"):
            with pytest.raises(Refused, match="reach") as e:
                net.call("GET", url)
            assert e.value.status is None
    assert tries == ["a.test"] * 4 + ["b.test"] * 4
    tries.clear()
    with pytest.raises(Refused):
        net.call("GET", "http://a.test/x")  # outside a command every call tries again
    assert len(tries) == 4


def test_net_does_not_replay_posts_after_send(monkeypatch):
    from orch import net
    from orch.errors import Refused

    tries = []
    own_sleeps(monkeypatch)

    def reset(req, timeout, **kw):
        tries.append(1)
        raise ConnectionResetError("reset")  # raised after the request went out

    monkeypatch.setattr(net.urllib.request, "urlopen", reset)
    for method, url, n in (
        ("POST", "http://x.test/v1/files", 1),
        ("GET", "http://x.test/v1/files", 4),
        ("POST", "http://x.test/v1/messages", 4),
    ):
        tries.clear()
        try:
            net.call(method, url, body={"a": 1} if method == "POST" else None)
        except Refused:
            pass
        assert len(tries) == n, (method, url)


# ---- note, extend, replace, paging, Shared tab (W2-L10) --------------------------------------------


def test_note_vector_decrypts_and_encrypt_matches_it_byte_for_byte():
    good = VEC["good_with_note"]
    blob = bytes.fromhex(good["blob_hex"])
    key = publish.b64u_decode(good["key_b64url"])
    header, content = publish.decrypt(blob, key)
    assert header["note"].startswith("Here is the file") and header["size"] == len(content)
    again, _ = publish.encrypt(
        content, header["name"], header["type"], key=key, iv=blob[4:16], note=header["note"]
    )
    assert again == blob


def test_note_goes_into_the_encrypted_header_only(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("hello")
    out = json.loads(run("publish", "file", "a.txt", "--note", "  Here you go.\n— Anna ", "--json")[1])
    blob = pub.files[out["id"]]
    assert b"Here you go" not in blob
    key = publish.b64u_decode(out["link"].split("#k=")[1])
    assert publish.decrypt(blob, key)[0]["note"] == "Here you go. — Anna"
    assert all(b"Anna" not in c[1].encode() for c in pub.calls)


def test_note_too_long_is_refused_before_upload(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("x")
    code, _, err = run("publish", "file", "a.txt", "--note", "x" * 281)
    assert code == 2 and "longer than 280" in err
    assert not pub.files


def test_extend_keeps_the_link_and_expired_is_not_revived(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("x")
    fid = json.loads(run("publish", "file", "a.txt", "--json")[1])["id"]

    def patch(m, q, body):
        if m.group(1) != fid:
            return 410, {"error": "gone", "message": "gone"}
        assert json.loads(body) == {"days": 14}
        return 200, {"id": fid, "expires_at": "2026-11-23T09:30:00Z"}

    pub.route("PATCH", r"/v1/files/(f_[a-z0-9]+)", patch)
    code, out, _ = run("publish", "extend", fid, "--days", "14")
    assert code == 0 and "a.txt now expires" in out and "Same link." in out
    code, _, err = run("publish", "extend", "f_old000000000000", "--days", "7")
    assert code == 2 and "This link has expired." in err
    assert run("publish", "extend", "not-an-id", "--days", "7")[0] == 2


def test_extend_says_when_nothing_changed(proj, run, pub):
    """ORCH-6918: the server never makes a link end sooner; the old date is not told as a new one."""
    from datetime import UTC, datetime, timedelta

    def at(days):
        return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    connect(run, pub)
    (proj / "a.txt").write_text("x")
    fid = json.loads(run("publish", "file", "a.txt", "--json")[1])["id"]
    ends = [at(30)]
    pub.route("PATCH", r"/v1/files/(f_[a-z0-9]+)", lambda m, q, b: (200, {"id": fid, "expires_at": ends[0]}))
    day = publish.net.when(ends[0]).rsplit(" ", 1)[0]
    # not known here with that date, then known: the same words
    for _ in range(2):
        code, out, _err = run("publish", "extend", fid, "--days", "3")
        assert code == 0 and f"Nothing changed: the link lasts until {day} already." in out
        assert "now expires" not in out
    assert json.loads(run("publish", "extend", fid, "--days", "3", "--json")[1])["changed"] is False
    ends[0] = at(60)
    code, out, _err = run("publish", "extend", fid, "--days", "60")
    assert code == 0 and "a.txt now expires" in out and "Nothing changed" not in out
    ends[0] = None
    assert "Nothing changed: the link has no end date." in run("publish", "extend", fid, "--days", "3")[1]


def test_replace_swaps_content_and_keeps_the_link(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("one")
    first = json.loads(run("publish", "file", "a.txt", "--json")[1])
    (proj / "b.txt").write_text("two two")

    def put(m, q, body):
        assert q == {"size": ["7"]}
        pub.files[m.group(1)] = body
        pub.file_sizes[m.group(1)] = int(q["size"][0])
        return 200, {
            "id": m.group(1),
            "url": f"{pub.url}/f/{m.group(1)}",
            "size": pub.file_sizes[m.group(1)],
            "expires_at": None,
        }

    pub.route("PUT", r"/v1/files/(f_[a-z0-9]+)", put)
    again = json.loads(run("publish", "file", "b.txt", "--replace", first["id"], "--note", "v2", "--json")[1])
    assert again["link"] == first["link"] and again["name"] == "b.txt"
    assert again["size"] == 7
    assert any(c[0] == "PUT" and c[1] == f"/v1/files/{first['id']}?size=7" for c in pub.calls)
    key = publish.b64u_decode(first["link"].split("#k=")[1])
    header, content = publish.decrypt(pub.files[first["id"]], key)
    assert content == b"two two" and header["note"] == "v2"
    assert "Replaced b.txt" in run("publish", "file", "b.txt", "--replace", first["id"])[1]
    assert "b.txt" in run("publish", "list")[1]


def test_replace_without_the_key_is_refused_plainly(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("x")
    code, _, err = run("publish", "file", "a.txt", "--replace", "f_other000000000000")
    assert code == 2 and "only kept on the computer that shared it" in err
    assert run("publish", "file", "a.txt", "--replace", "f_other000000000000", "--days", "3")[0] == 2


def test_list_follows_paging_beyond_100_files(proj, run, pub):
    connect(run, pub)
    rows = [
        {"id": f"f_{i:016x}", "size": 1, "created_at": "2026-11-04T10:05:00Z", "expires_at": None}
        for i in range(130)
    ]

    def page(m, q, b):
        start = int(q["after"][0]) if q.get("after") else 0
        chunk = rows[start : start + 100]
        return 200, {"items": chunk, "next": str(start + 100) if start + 100 < len(rows) else None}

    pub.routes.insert(0, ("GET", "/v1/files", page))
    out = json.loads(run("publish", "list", "--json")[1])
    assert len(out["files"]) == 130


def rows(v, tag=None):
    return [
        i for b in v["blocks"] if b.get("type") == "list" for i in b["items"] if tag in (None, i.get("tag"))
    ]


def test_view_json_lists_files_without_any_key(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("hello report")
    link = json.loads(run("publish", "file", "a.txt", "--json")[1])["link"]
    key = link.split("#k=")[1]
    code, out, _ = run("publish", "view", "--json")
    v = json.loads(out)
    assert code == 0 and v["schema"] == "orch.addon-view/1" and key not in out and "#k=" not in out
    (row,) = rows(v, "file")
    assert all(b["compact"] is True for b in v["blocks"] if b["type"] == "list")
    assert (
        row["title"] == "a.txt" and "link" not in row
    )  # no https link: it is copied by its id, with the key kept here
    # The end is shown once (the fake has none).
    assert row["subtitle"] == "No note" and row["meta"] == ["Kept"]
    ops = [(a["label"], a["action"]["op"]) for a in row["actions"]]
    assert ops == [
        ("Copy link", "link.copy"),
        ("Extend", "link.extend"),
        ("Pin", "link.pin"),
        ("Remove preview", "link.unpreview"),
        ("Stop sharing", "link.stop"),
    ]
    assert row["actions"][-1]["tone"] == "bad"
    assert re.fullmatch(r"f_[a-z0-9]+", row["actions"][0]["action"]["args"]["id"])
    assert v["header"]["button"] == {"label": "Share a file", "action": {"op": "link.share"}}
    assert v["blocks"][-1]["type"] == "footnote"
    # the box title adds to the page title Shared, and no unexplained place for apps (daily look 23 Nov)
    assert all(b.get("title") not in ("Shared", "Publish") for b in v["blocks"])
    assert "portal" not in v["blocks"][-1]["text"] and "app" not in v["blocks"][-1]["text"]


def test_view_apps_say_plainly_who_can_open_them():
    assert publish._app_access({"reach": "public", "auth": True}) == "Anyone with the link"
    assert publish._app_access({"reach": "public", "auth": False}) == "Anyone"
    assert (
        publish._app_access({"reach": "private", "auth": True})
        == "People on your private network with the link"
    )
    assert publish._app_access({"public": True}) == "Anyone"  # an older server
    assert publish._app_state({"status": "stopped"}) == "Stopped"


def test_view_counts_apps_and_gives_them_open(proj, run, pub, monkeypatch):
    connect(run, pub)
    monkeypatch.setattr(
        publish,
        "list_all",
        lambda root, timeout=None, quick=False: {
            "files": [],
            "apps": [
                {
                    "name": "tracker",
                    "stack": "docker",
                    "status": "running",
                    "awake": True,
                    "reach": "public",
                    "auth": True,
                    "url": "https://x.test/a/tracker",
                    "link": "https://x.test/a/tracker/?token=secrettokensecret1",
                    "expires_at": None,
                    "updated_at": "2026-11-28T16:00:00Z",
                },
                {"name": "old", "status": "stopped", "reach": "private", "auth": False, "expires_at": None},
                {"name": "napper", "status": "running", "awake": False, "url": "https://x.test/a/napper"},
            ],
        },
    )
    v = publish.view(proj)
    apps = {"items": {i["title"]: i for i in rows(v, "app")}}
    assert rows(v, "file") == [] and set(apps["items"]) == {"tracker", "old", "napper"}
    assert "ask a helper" not in v["blocks"][-1]["text"] and "portal" not in v["blocks"][-1]["text"]
    copy = {"label": "Copy link", "action": {"op": "app.copy", "args": {"name": "tracker"}}}
    settings = {"label": "Settings", "action": {"op": "app.settings", "args": {"name": "tracker"}}}
    opened = {"label": "Open", "action": {"op": "app.open", "args": {"name": "tracker"}}}
    pin = {"label": "Pin", "action": {"op": "app.pin", "args": {"name": "tracker"}}}
    tracker, old, napper = apps["items"]["tracker"], apps["items"]["old"], apps["items"]["napper"]
    assert tracker["actions"] == [opened, copy, settings, pin]
    assert tracker["meta"] == ["Kept"]
    assert tracker["chips"] == [{"label": "Anyone with the link", "tone": "warn"}]
    assert tracker["subtitle"].startswith("Running \u00b7 Docker app \u00b7 Published ")
    # stopped: no Open
    assert [a["label"] for a in old["actions"]] == ["Copy link", "Settings", "Pin"]
    assert old["subtitle"].endswith("People on your private network")
    assert napper["subtitle"].startswith("Sleeping")
    assert "token" not in json.dumps(v)  # the private link's key never enters the view


def test_view_keeps_listing_apps_when_publish_cannot_be_reached(proj, run, pub, monkeypatch):
    """ORCH-2465: the short try of the Publish page fell back to this computer's record, which knew no apps,
    so a running app vanished from the page. The record now keeps the apps as last seen."""
    connect(run, pub)
    calls = {"n": 0}
    real = publish._api

    def api(root, method, path, *a, **kw):
        if path.startswith("/v1/apps") and method == "GET":
            calls["n"] += 1
            if calls["n"] > 1:
                raise Refused("Publish can't be reached (timed out).")
            return {
                "items": [
                    {
                        "name": "rust-test",
                        "status": "running",
                        "awake": True,
                        "reach": "public",
                        "auth": True,
                        "url": "https://x.test/a/rust-test",
                        "expires_at": None,
                    }
                ],
                "next": None,
            }
        return real(root, method, path, *a, **kw)

    monkeypatch.setattr(publish, "_api", api)
    monkeypatch.setattr(publish, "unreachable", lambda e: True)
    assert [a["name"] for a in publish.list_all(proj, quick=True)["apps"]] == ["rust-test"]
    led = json.loads(publish._ledger_path(proj).read_text())
    assert led["apps"][0]["name"] == "rust-test" and "status" not in led["apps"][0]
    v = publish.view(proj)
    assert v.get("notice_tone") == "warn"
    (app,) = rows(v, "app")
    assert app["title"] == "rust-test"
    assert app["subtitle"].startswith("State unknown right now")


def test_publish_view_with_a_running_app_passes_the_view_check(tmp_path, monkeypatch):
    """ORCH-2465 root cause: the app row's Open was a row action with a plain link, which the view check
    refuses: the whole view was dropped and the page kept the last one (files only). It must pass."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workspace-addons" / "dashboard" / "src"))
    views = pytest.importorskip("orch_dashboard.views")
    from orch import net

    app = {
        "name": "rust-test",
        "stack": "docker",
        "status": "running",
        "awake": True,
        "reach": "public",
        "auth": True,
        "url": "https://pub.example.test/a/rust-test",
        "expires_at": None,
        "updated_at": "2026-11-28T16:22:00Z",
    }
    file = {"id": "f_abc123", "name": "a.html", "size": 3, "expires_at": "2026-12-04T12:00:00Z"}
    monkeypatch.setattr(net, "load_service", lambda root, name: {"url": "https://pub.example.test"})
    monkeypatch.setattr(publish, "list_all", lambda *a, **k: {"files": [dict(file)], "apps": [dict(app)]})
    (tmp_path / ".orch").mkdir()
    checked = views.check_view(json.loads(json.dumps(publish.view(tmp_path))))
    assert checked is not None
    (app_row,) = rows(checked, "app")
    assert [a["action"]["op"] for a in app_row["actions"]] == [
        "app.open",
        "app.copy",
        "app.settings",
        "app.pin",
    ]
    assert [i["title"] for i in rows(checked, "file")] == ["a.html"]


def test_app_settings_change_without_upload_and_keep_the_link(proj, run, pub):
    """ORCH-2465: `orch publish settings <app>` changes reach, auth, days and the private link on the server
    without a new upload; a new private link is saved here, an app opened up forgets its saved one."""
    connect(run, pub)
    make_app(proj)
    assert run("publish", "app", "myapp")[0] == 0
    code, out, err = run("publish", "settings", "weekly-report", "--new-token", "--days", "3", "--json")
    assert code == 0, err
    assert pub.patched == {"new_token": ["1"], "days": ["3"]}
    assert json.loads(out)["link"].endswith("/a/weekly-report/?token=apv_New9Token8Fresh7Link6")
    assert "view_token" not in out
    tokens = json.loads(publish._tokens_path(proj).read_text())
    assert tokens["weekly-report"] == "apv_New9Token8Fresh7Link6"
    code, out, err = run("publish", "settings", "weekly-report", "--no-auth", "--private", "--json")
    assert code == 0, err
    assert pub.patched == {"reach": ["private"], "auth": ["0"]}
    assert "weekly-report" not in json.loads(publish._tokens_path(proj).read_text())
    assert run("publish", "settings", "weekly-report")[0] == 2  # nothing to change
    assert run("publish", "settings", "weekly-report", "--days", "3", "--permanent")[0] == 2
    pub.no_patch = True
    code, out, err = run("publish", "settings", "weekly-report", "--auth")
    assert code == 2 and "update" in err + out


def test_publish_has_a_shared_tab():
    import tomllib

    toml = Path(publish.__file__).parent / "builtin" / "publish" / "orch-addon.toml"
    assert tomllib.loads(toml.read_text())["dashboard"]["label"] == "Publish"


def test_net_verifies_tls_with_the_windows_store_on_windows(monkeypatch):
    """A fresh Windows PC fetches missing root certificates only when Windows checks a certificate itself:
    Python's own check failed the first relay connect ("unable to get local issuer certificate"). On Windows
    net hands the check to Windows (truststore); elsewhere urlopen keeps Python's default."""
    import ssl
    import types

    from orch import net

    made = []

    class Ctx:
        def __init__(self, proto):
            made.append(proto)

    monkeypatch.setitem(sys.modules, "truststore", types.SimpleNamespace(SSLContext=Ctx))
    monkeypatch.setattr(net.sys, "platform", "win32")
    net._tls.cache_clear()
    seen = []

    class Resp(io.BytesIO):
        status = 200

    def ok(req, timeout, context=None):
        seen.append(context)
        return Resp(b"{}")

    monkeypatch.setattr(net.urllib.request, "urlopen", ok)
    try:
        net.call("GET", "https://relay.example/health")
        assert isinstance(seen[0], Ctx) and made == [ssl.PROTOCOL_TLS_CLIENT]
        net.call("GET", "https://relay.example/health")
        assert seen[1] is seen[0] and len(made) == 1  # one context per process
    finally:
        net._tls.cache_clear()


def test_net_keeps_pythons_tls_default_elsewhere(monkeypatch):
    from orch import net

    monkeypatch.setattr(net.sys, "platform", "linux")
    net._tls.cache_clear()
    try:
        assert net._tls() is None
    finally:
        net._tls.cache_clear()


# ---- secret scan before every upload (#861) --------------------------------------------------------------

PLANT = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"  # a made-up GitHub token shape


def _no_echo(*texts):
    assert all(PLANT not in t and PLANT[4:] not in t for t in texts)


MP4_LIKE = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 400  # a binary blob with a video header


def test_a_file_with_a_secret_inside_is_shared_since_contents_are_not_scanned(proj, run, pub):
    """ORCH-4021 (owner, 12 Dec 2026): publish scans names and the note, never what is inside a file."""
    connect(run, pub)
    (proj / "settings.env").write_text(f"A=1\nTOKEN={PLANT}\n")
    code, out, err = run("publish", "file", "settings.env")
    assert code == 0, (out, err)
    assert len(pub.files) == 1
    (proj / "clip.mp4").write_bytes(MP4_LIKE)  # compressed video was always refused before
    pub.files.clear()
    code, out, err = run("publish", "file", "clip.mp4")
    assert code == 0, (out, err)
    assert len(pub.files) == 1


def test_a_file_with_a_secret_in_the_note_is_still_refused(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("fine")
    n = len(pub.calls)
    code, out, err = run("publish", "file", "a.txt", "--note", f"the key is {PLANT}")
    assert code != 0
    _no_echo(out, err)
    assert not pub.files and len(pub.calls) == n


def test_folder_with_a_secret_inside_is_shared_and_a_binary_passes(proj, run, pub):
    connect(run, pub)
    site = proj / "site"
    (site / "js").mkdir(parents=True)
    (site / "index.html").write_text("<h1>hi</h1>")
    (site / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes(range(256)) * 20)
    (site / "clip.mp4").write_bytes(MP4_LIKE)
    code, out, _ = run("publish", "file", "site")
    assert code == 0, out
    (site / "js" / "app.js").write_text(f"x = 1;\nconst k = '{PLANT}';\n")
    pub.files.clear()
    code, out, err = run("publish", "file", "site")
    assert code == 0, (out, err)
    assert len(pub.files) == 1


def test_app_deploy_with_a_secret_inside_goes_up(proj, run, pub):
    connect(run, pub)
    app = make_app(proj)
    (app / "config.py").write_text(f"X = 1\nKEY = '{PLANT}'\n")
    code, out, err = run("publish", "app", str(app))
    assert code == 0, (out, err)
    assert pub.apps


def test_app_deploy_names_the_files_it_left_out_and_the_next_step(proj, run, pub):
    """ORCH-5479: an app went up without its secrets.py and nothing said so."""
    connect(run, pub)
    app = make_app(proj)
    (app / "secrets.py").write_text("X = 1\n")
    code, out, err = run("publish", "app", str(app))
    assert code == 0, (out, err)
    assert "secrets.py" not in tarfile.open(fileobj=io.BytesIO(pub.apps["weekly-report"]["tar"])).getnames()
    assert "Left out (look like secrets): secrets.py" in out
    assert "rename it" in out and "orch publish env set weekly-report NAME" in out
    assert json.loads(run("publish", "app", str(app), "--json")[1])["skipped"] == ["secrets.py"]
    (app / "secrets.py").unlink()
    code, out, _ = run("publish", "app", str(app))
    assert code == 0 and "Left out" not in out


def test_replace_with_a_secret_inside_goes_through(proj, run, pub):
    connect(run, pub)
    (proj / "a.txt").write_text("fine")
    res = json.loads(run("publish", "file", "a.txt", "--json")[1])
    (proj / "a.txt").write_text(f"token {PLANT}")

    def put(m, q, body):
        pub.files[m.group(1)] = body
        return 200, {"id": m.group(1), "url": f"{pub.url}/f/{m.group(1)}", "size": 1, "expires_at": None}

    pub.route("PUT", r"/v1/files/(f_[a-z0-9]+)", put)
    code, out, err = run("publish", "file", "a.txt", "--replace", res["id"])
    assert code == 0, (out, err)


NAME_TOKEN = "sk-live-" + "zq8wm2rt5yp1xk7nb4vc"  # a made-up key shape that also fits an app name


def test_file_with_a_secret_in_its_name_is_refused_and_a_harmless_name_shares(proj, run, pub):
    connect(run, pub)
    (proj / f"{PLANT}.txt").write_text("clean")
    n = len(pub.calls)
    code, out, err = run("publish", "file", f"{PLANT}.txt")
    assert code != 0 and "file's name" in err and "Nothing was shared" in err
    _no_echo(out, err)
    assert len(pub.calls) == n
    (proj / "token-refresh-fix.patch").write_text("clean")
    assert run("publish", "file", "token-refresh-fix.patch")[0] == 0


def test_folder_and_member_names_are_scanned_and_never_quoted(proj, run, pub):
    connect(run, pub)
    site = proj / "site"
    (site / "quarter").mkdir(parents=True)
    (site / "meeting notes.html").write_text("<h1>hi</h1>")
    (site / "quarter" / "agenda.txt").write_text("clean")
    code, out, _ = run("publish", "file", "site")
    assert code == 0, out
    n = len(pub.calls)
    secret_dir = site / "quarter" / PLANT
    secret_dir.mkdir()
    (secret_dir / "agenda.txt").write_text("clean")
    code, out, err = run("publish", "file", "site")
    assert code != 0 and "name in the folder" in err
    _no_echo(out, err)
    secret_dir.rename(site / "quarter" / "ok")
    if sys.platform != "win32":  # a name the viewer rejects is quoted by that refusal: the scan runs first
        (site / f"a\\{PLANT}.txt").write_text("clean")
        code, out, err = run("publish", "file", "site")
        assert code != 0 and "name in the folder" in err
        _no_echo(out, err)
        (site / f"a\\{PLANT}.txt").unlink()
    outer = proj / PLANT
    site.rename(outer)
    code, out, err = run("publish", "file", PLANT)
    assert code != 0 and "folder's name" in err
    _no_echo(out, err)
    assert len(pub.calls) == n
    (outer / "quarter" / "agenda.txt").write_text(f"TOKEN={PLANT}")  # contents are not scanned (ORCH-4021)
    outer.rename(site)
    code, out, err = run("publish", "file", "site")
    assert code == 0, (out, err)


def test_app_name_and_member_paths_are_scanned_before_upload(proj, run, pub):
    connect(run, pub)
    app = make_app(proj)
    (app / "docs").mkdir()
    (app / "docs" / "token-refresh-fix.md").write_text("clean")
    code, out, _ = run("publish", "app", str(app))
    assert code == 0, out
    n = len(pub.calls)
    (app / "docs" / f"{PLANT}.md").write_text("clean")
    code, out, err = run("publish", "app", str(app))
    assert code != 0 and "name in the app" in err
    _no_echo(out, err)
    (app / "docs" / f"{PLANT}.md").unlink()
    (app / "app.toml").write_text(f'name = "{NAME_TOKEN}"\nstack = "static"\n')
    code, out, err = run("publish", "app", str(app))
    assert code != 0 and "app's name" in err
    assert NAME_TOKEN not in out + err and NAME_TOKEN[8:] not in out + err
    assert len(pub.calls) == n


def test_left_out_names_with_a_secret_are_not_repeated(proj, run, pub):
    """ORCH-2220: a file the folder share leaves out is listed by name ("Left out"). That list is printed and
    kept in a helper's log, so a left-out path that itself holds a token is counted but never repeated."""
    connect(run, pub)
    site = proj / "site"
    (site / PLANT).mkdir(parents=True)
    (site / "index.html").write_text("<h1>hi</h1>")
    (site / PLANT / "server.pem").write_text("x")
    (site / f"secrets.{PLANT}").write_text("x")
    (site / "api.key").write_text("x")
    code, out, err = run("publish", "file", "site")
    assert code == 0 and "Left out (look like secrets):" in out and "api.key" in out
    _no_echo(out, err)
    code, out, err = run("publish", "file", "site", "--json")
    _no_echo(out, err)
    res = json.loads(out)
    assert res["files"] == ["index.html"]
    assert sorted(res["skipped"]) == [publish.NAME_HIDDEN, publish.NAME_HIDDEN, "api.key"]
    leaks = [
        p
        for p in (proj / ".orch").rglob("*")
        if p.is_file() and PLANT in p.read_text("utf-8", errors="ignore")
    ]
    assert leaks == []


def test_app_archive_carries_nothing_about_this_computers_account(proj):
    """ORCH-2220: the app archive goes to the publish server. tar would put the login name, the group and
    their ids of whoever packed it into every entry: they stay here."""
    app = make_app(proj)
    (app / "docs").mkdir()
    (app / "docs" / "notes.md").write_text("clean")
    for extra in ({}, {"reach": "private", "auth": True}):  # with and without the rewritten app.toml
        members = tarfile.open(
            fileobj=io.BytesIO(publish.pack(app, root=proj, name="shop", **extra))
        ).getmembers()
        assert {m.name for m in members} >= {"app.toml", "docs/notes.md"}
        assert all((m.uname, m.gname, m.uid, m.gid) == ("", "", 0, 0) for m in members)


def test_generated_app_templates_pass_the_scan(tmp_path):
    from orch import templates

    for stack in ("static", "python", "node", "docker"):
        d = tmp_path / stack
        templates.create(stack, "none", d)
        publish.pack(d, None, None, None)


# ---- an app's own variables (ORCH-2484) ---------------------------------------------------------------


def _deployed(proj, run, pub):
    connect(run, pub)
    make_app(proj)
    assert run("publish", "app", "myapp")[0] == 0


class _Pipe(io.StringIO):
    def isatty(self):
        return False


def test_env_set_from_a_pipe_list_and_unset_never_show_the_value(proj, run, pub, monkeypatch):
    _deployed(proj, run, pub)
    monkeypatch.setattr(sys, "stdin", _Pipe("tok-s3cr3t-value\n"))
    code, out, err = run("publish", "env", "set", "weekly-report", "API_TOKEN")
    assert code == 0, err
    assert pub.env["weekly-report"] == {"API_TOKEN": "tok-s3cr3t-value"}  # one trailing newline dropped
    assert "API_TOKEN" in out and "restarted" in out and "s3cr3t" not in out
    code, out, _ = run("publish", "env", "list", "weekly-report", "--json")
    assert code == 0 and "s3cr3t" not in out
    assert [v["name"] for v in json.loads(out)["vars"]] == ["API_TOKEN"]
    code, out, _ = run("publish", "env", "unset", "weekly-report", "API_TOKEN")
    assert code == 0 and "no variables" in out
    assert pub.env["weekly-report"] == {}


def test_env_change_says_what_to_do_when_the_app_did_not_start(proj, run, pub, monkeypatch):
    """ORCH-5610: the server answers status "failed" when the app does not pass its health check with the new
    variables. The line says so with the next step (R8.4), never 'It is failed'."""
    _deployed(proj, run, pub)
    pub.apps["weekly-report"]["status"] = "failed"
    monkeypatch.setattr(sys, "stdin", _Pipe("tok-s3cr3t-value\n"))
    for words in (("set", "API_TOKEN"), ("unset", "API_TOKEN")):
        code, out, err = run("publish", "env", words[0], "weekly-report", words[1])
        assert code == 0, err
        assert "did not start after the change and is down now" in out
        assert (
            "orch publish env set weekly-report NAME" in out and "orch publish restart weekly-report" in out
        )
        assert "Its log shows when you deploy it again" in out
        assert "It is failed" not in out and "restarted" not in out and "s3cr3t" not in out
    code, out, _ = run("publish", "env", "list", "weekly-report")
    assert code == 0 and "did not start" not in out  # the list only reads: no restart happened


def test_env_value_on_the_command_line_is_refused(proj, run, pub):
    _deployed(proj, run, pub)
    code, out, err = run("publish", "env", "set", "weekly-report", "API_TOKEN=s3cr3t")
    assert code == 2 and "command line" in out + err
    assert "s3cr3t" not in out + err
    assert not any(c[0] == "PATCH" and "/env" in c[1] for c in pub.calls)


def test_env_typed_value_is_asked_without_echo(proj, run, pub, monkeypatch):
    _deployed(proj, run, pub)

    class Tty(io.StringIO):
        def isatty(self):
            return True

    asked = []
    monkeypatch.setattr(sys, "stdin", Tty(""))
    monkeypatch.setattr("getpass.getpass", lambda prompt: asked.append(prompt) or "typed-value")
    assert run("publish", "env", "set", "weekly-report", "A", "B")[0] == 0
    assert pub.env["weekly-report"] == {"A": "typed-value", "B": "typed-value"}
    assert len(asked) == 2 and "not shown" in asked[0]


def test_env_from_a_dotenv_file(proj, run, pub):
    _deployed(proj, run, pub)
    (proj / "app.env").write_text(
        '# keys\n\nexport API_KEY=abc  # comment\nQUOTED="a b\\t\\"c\\""\nRAW=\'x$Y #z\'\nEMPTY=\n'
    )
    code, out, err = run("publish", "env", "set", "weekly-report", "--from", "app.env")
    assert code == 0, err
    assert pub.env["weekly-report"] == {"API_KEY": "abc", "QUOTED": 'a b\t"c"', "RAW": "x$Y #z", "EMPTY": ""}
    assert "abc" not in out
    # only the named ones
    pub.env.clear()
    assert run("publish", "env", "set", "weekly-report", "RAW", "--from", "app.env")[0] == 0
    assert pub.env["weekly-report"] == {"RAW": "x$Y #z"}


def test_env_from_a_dotenv_file_with_a_byte_order_mark(proj, run, pub):
    """ORCH-5665: Windows PowerShell 5 writes UTF-8 with a byte order mark; line 1 was refused as not
    NAME=value."""
    _deployed(proj, run, pub)
    (proj / "app.env").write_bytes(b"\xef\xbb\xbfAPI_KEY=abc\r\nSECOND=x\r\n")
    code, _, err = run("publish", "env", "set", "weekly-report", "--from", "app.env")
    assert code == 0, err
    assert pub.env["weekly-report"] == {"API_KEY": "abc", "SECOND": "x"}


def test_dotenv_quoted_values_with_comments_and_broken_quotes():
    assert publish.parse_dotenv("A=\"x y\" # note\nB='z'  #c\n") == {"A": "x y", "B": "z"}
    for bad in ('A="open-s3cr3t\n', "A='x' tail-s3cr3t\n"):
        with pytest.raises(Refused) as e:
            publish.parse_dotenv(bad)
        assert "Line 1" in str(e.value) and "s3cr3t" not in str(e.value)


def test_dotenv_bad_line_names_only_its_number():
    with pytest.raises(Refused) as e:
        publish.parse_dotenv("OK=1\nsecret-without-equals-s3cr3t\n")
    assert "Line 2" in str(e.value) and "s3cr3t" not in str(e.value)


def test_env_bad_names_are_refused_before_sending(proj, run, pub):
    _deployed(proj, run, pub)
    for bad in ("lower", "1A", "A-B"):
        assert run("publish", "env", "unset", "weekly-report", bad)[0] == 2
    assert not any(c[0] == "PATCH" and "/env" in c[1] for c in pub.calls)


def test_env_multi_line_value_is_refused_before_sending(proj, run, pub, monkeypatch):
    _deployed(proj, run, pub)
    monkeypatch.setattr(sys, "stdin", _Pipe("l1-s3cr3t\nl2\n"))
    code, out, err = run("publish", "env", "set", "weekly-report", "PEM")
    assert code == 2 and "one line" in out + err and "s3cr3t" not in out + err
    assert not any(c[0] == "PATCH" and "/env" in c[1] for c in pub.calls)


def test_env_piped_value_is_for_one_name(proj, run, pub, monkeypatch):
    _deployed(proj, run, pub)
    monkeypatch.setattr(sys, "stdin", _Pipe("v"))
    code, out, err = run("publish", "env", "set", "weekly-report", "A", "B")
    assert code == 2 and "one variable" in out + err


@pytest.mark.parametrize("length", [200, 201, 300])
def test_publish_with_app_and_long_footnote_stays_visible(tmp_path, monkeypatch, length):
    from jsonschema import Draft202012Validator

    repo = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(repo / "workspace-addons" / "dashboard" / "src"))
    from orch_dashboard.views import check_view

    validator = Draft202012Validator(json.loads((repo / "contracts" / "addon-view.schema.json").read_text()))

    monkeypatch.setattr(publish.net, "load_service", lambda *a: {})
    monkeypatch.setattr(
        publish,
        "list_all",
        lambda *a, **kw: {
            "files": [],
            "apps": [{"id": "a_demo123", "name": "demo-app", "stack": "python"}],
        },
    )
    original = publish.view(tmp_path)
    assert len(publish.LINK_NOTE_WORDS) <= 200
    validator.validate(original)
    footnote = next(b for b in original["blocks"] if b["type"] == "footnote")
    footnote["text"] = "x" * length
    out = check_view(original)
    assert out is not None
    assert [i["title"] for i in rows(out, "app")] == ["demo-app"]
    assert out["header"] == original["header"]
    assert len(out["blocks"]) == len(original["blocks"])
    text = next(b["text"] for b in out["blocks"] if b["type"] == "footnote")
    assert text == ("x" * 199 + "…" if length > 200 else "x" * length)
    assert footnote["text"] == "x" * length
    validator.validate(out)


def test_app_domain_set_check_show_and_remove(proj, run, pub):
    """ORCH-3269: `orch publish domain <app> [<domain>] [--check|--remove]` gives an app its own domain; the
    answer lists the DNS entries to make while it waits and the next step; the default link stays."""
    connect(run, pub)
    make_app(proj)
    assert run("publish", "app", "myapp")[0] == 0
    code, out, err = run("publish", "domain", "weekly-report")
    assert code == 0, err
    assert "has no own domain" in out and "orch publish domain weekly-report <your domain>" in out
    code, out, err = run("publish", "domain", "weekly-report", "Travel.Example.com.")
    assert code == 0, err
    assert json.loads(pub.calls[-1][3]) == {"domain": "travel.example.com"}
    assert "waiting for its DNS entries" in out and "_orch-publish.travel.example.com" in out
    assert "wildcard" in out and "A entry for the name itself" in out  # ORCH-3498
    assert "203.0.113.10" in out and "orch publish domain weekly-report --check" in out
    pub.dns_ok = True
    code, out, err = run("publish", "domain", "weekly-report", "--check", "--json")
    assert code == 0, err
    assert json.loads(out)["domain"]["status"] == "ready"
    code, out, err = run("publish", "domain", "weekly-report")
    assert code == 0 and "travel.example.com works: https://travel.example.com" in out
    assert "Keep its TXT entry" in out
    code, out, err = run("publish", "domain", "weekly-report", "--remove")
    assert code == 0 and "default link stays" in out
    assert run("publish", "domain", "weekly-report", "--check")[0] == 2  # nothing to check any more


def test_app_domain_of_a_private_app_shows_the_reason_and_no_dns_entries():
    """ORCH-5325: an app with an own domain that is switched to the private network answers nothing on that
    name; the server says so (status "waiting", reason in `problem`). The DNS entries are right already, so
    the answer shows the reason and no DNS entries, and the next step is not "make the DNS entries"."""
    from types import SimpleNamespace

    from orch import nextstep

    reason = "This app is on the private network now, so nothing answers on its own domain."
    row = {
        "host": "travel.example.com",
        "url": "https://travel.example.com",
        "status": "waiting",
        "problem": reason,
        "records": [
            {"type": "TXT", "name": "_orch-publish.travel.example.com", "value": "orch-publish=" + "a1" * 16},
            {"type": "A", "name": "travel.example.com", "value": "203.0.113.10"},
        ],
    }
    args = SimpleNamespace(name="weekly-report")
    app = {"name": "weekly-report", "reach": "private", "domain": row}
    out = publish.domain_text(app)
    assert reason in out and "travel.example.com" in out
    for dns in ("DNS", "203.0.113.10", "_orch-publish", "wildcard", "where you bought", "up to an hour"):
        assert dns not in out, out
    step = nextstep.hint("publish domain", app, args)
    assert "DNS" not in step and "--check" not in step
    assert "orch publish settings weekly-report --public" in step
    # an older server gives no reason: the answer still says why and what to do
    out = publish.domain_text({**app, "domain": {**row, "problem": None}})
    assert "private network" in out and "DNS" not in out
    assert "orch publish settings weekly-report --public" in out
    # a public app that waits: nothing changes
    app = {"name": "weekly-report", "reach": "public", "domain": {**row, "problem": "No DNS entry yet."}}
    out = publish.domain_text(app)
    assert "waiting for its DNS entries" in out and "203.0.113.10" in out and "No DNS entry yet." in out
    assert nextstep.hint("publish domain", app, args).endswith("orch publish domain weekly-report --check")


def test_app_domain_refuses_bad_names_and_says_when_the_server_has_it_off(proj, run, pub):
    connect(run, pub)
    make_app(proj)
    assert run("publish", "app", "myapp")[0] == 0
    before = len(pub.calls)
    for bad in (
        "https://travel.example.com",
        "travel.example.com/x",
        "203.0.113.10",
        "nodot",
        "a_b.example.com",
    ):
        code, out, err = run("publish", "domain", "weekly-report", bad)
        assert code == 2 and "like travel.example.com" in out + err, bad
    assert len(pub.calls) == before  # nothing sent
    assert run("publish", "domain", "weekly-report", "x.example.com", "--check")[0] == 2
    pub.domains_off = True
    code, out, err = run("publish", "domain", "weekly-report", "travel.example.com")
    assert code == 2 and "own domains turned off" in out + err


def raw_on(pub):
    pub.me["rights"]["raw"] = True


def test_a_plain_link_needs_the_persons_yes_and_says_what_it_means(proj, run, pub):
    """ORCH-5069."""
    connect(run, pub)
    raw_on(pub)
    (proj / "Fotobuch Zürich.pdf").write_bytes(b"%PDF-1.7 pages")
    code, out, err = run("publish", "file", "Fotobuch Zürich.pdf", "--raw", "--hours", "48")
    assert code == 2 and not pub.files
    assert "Not encrypted: anyone with the link can download it" in out + err
    assert "the publish server can read it" in out + err and "Ask the person" in out + err
    code, out, _ = run("publish", "file", "Fotobuch Zürich.pdf", "--raw", "--hours", "48", "--yes")
    assert code == 0 and "Not encrypted" in out
    fid = next(iter(pub.files))
    link = f"{pub.url}/d/{fid}/Fotobuch%20Z%C3%BCrich.pdf"
    assert link in out.splitlines(), "the whole link stands on its own line"
    assert publish.plain_url(pub.url, fid, "Fotobuch Zürich.pdf") == link
    assert pub.files[fid] == b"%PDF-1.7 pages", "sent as it is"
    assert pub.raw[fid] == {"name": "Fotobuch Zürich.pdf", "hours": "48"}
    assert not (proj / ".orch/secrets/files/keys.json").exists(), "there is no key"
    assert "plain link, not encrypted" in run("publish", "list")[1]
    # the Publish page: said openly, and no Extend (its end is fixed)
    v = json.loads(run("publish", "view", "--json")[1])
    (row,) = [i for b in v["blocks"] if b["type"] == "list" for i in b["items"]]
    assert row["subtitle"].startswith("Plain link")
    assert {"label": "Who can open it", "value": "Anyone with the link, not encrypted"} in row["detail"]
    assert "Extend" not in [a["label"] for a in row["actions"]]
    assert run("publish", "delete", fid)[0] == 0 and not pub.files


def test_a_plain_link_is_refused_before_the_upload(proj, run, pub, monkeypatch):
    connect(run, pub)
    (proj / "a.pdf").write_bytes(b"%PDF")
    (proj / "site").mkdir()
    (proj / ".env").write_text("X=1")
    (proj / "empty.pdf").write_bytes(b"")

    def refused(words, *args):
        code, out, err = run("publish", "file", *args)
        assert code == 2 and words in out + err, out + err
        assert not [c for c in pub.calls if c[0] == "POST"]

    refused("Plain links are off for this workspace", "a.pdf", "--raw", "--yes")
    raw_on(pub)
    refused("between 1 and 168", "a.pdf", "--raw", "--yes", "--hours", "169")
    refused("between 1 and 168", "a.pdf", "--raw", "--yes", "--hours", "0")
    refused("one file, not a folder", "site", "--raw", "--yes")
    refused("never shares those", ".env", "--raw", "--yes")
    refused("empty", "empty.pdf", "--raw", "--yes")
    for flag in (["--permanent"], ["--days", "3"], ["--note", "x"], ["--replace", "f_a"], ["--no-preview"]):
        refused("does not go with --raw", "a.pdf", "--raw", "--yes", *flag)
    refused("only go with --raw", "a.pdf", "--hours", "3")
    refused("only go with --raw", "a.pdf", "--yes")
    pub.me["raw_max_mb"] = 0
    refused("bigger than 0 MB", "a.pdf", "--raw", "--yes")
    del pub.me["raw_max_mb"]  # an older server
    refused("can't make plain links yet", "a.pdf", "--raw", "--yes")


def test_the_skill_speaks_of_plain_links_only_when_they_are_on(proj, run, pub):
    skill = proj / ".agents/skills/orch-publish/SKILL.md"
    connect(run, pub)
    assert "--raw" not in skill.read_text(encoding="utf-8")
    raw_on(pub)
    assert run("publish", "whoami")[0] == 0
    text = skill.read_text(encoding="utf-8")
    assert "--raw" in text and "orch ask" in text and "NOT encrypted" in text


def test_a_changed_right_reaches_the_skill_copies_of_windows(proj, run, pub, monkeypatch):
    """Where links are not allowed (Windows) the agents' skill folders are copies: they follow a new right."""
    monkeypatch.setattr(harness, "_link_dir", lambda link, target: harness._copy_dir(target, link))
    folder = proj / ".agents/skills/orch-publish"
    if harness.is_link(folder):  # macOS and Linux: the same copy Windows gets
        folder.unlink()
        harness._copy_dir(harness.harness_dir(proj) / "skills" / "orch-publish", folder)
    assert (folder / harness.COPY_MARK).is_file()
    connect(run, pub)
    raw_on(pub)
    assert run("publish", "whoami")[0] == 0
    assert "--raw" in (folder / "SKILL.md").read_text(encoding="utf-8")
    pub.me["rights"]["raw"] = False
    assert run("publish", "whoami")[0] == 0
    assert "--raw" not in (folder / "SKILL.md").read_text(encoding="utf-8")
