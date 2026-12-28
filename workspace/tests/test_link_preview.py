"""ORCH-4629: the chat preview of a shared file: made here, on by default, never breaks a share."""

import base64
import io
import json
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageFile

from orch import linkpreview, look, net, publish
from orch.errors import Refused

W, H = linkpreview.SIZE


def frame() -> bytes:
    """Like the server's: solid outside, see-through inside."""
    x, y, w, h = linkpreview.WINDOW
    im = Image.new("RGBA", (W, H), "#edf0f3")
    im.paste((0, 0, 0, 0), (x, y, x + w, y + h))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def photo(size=(3000, 2000), fmt="JPEG", exif=None, color="#204080") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt, **({"exif": exif} if exif else {}))
    return out.getvalue()


class Server:
    """Stands in for publish: files, previews, the frame."""

    def __init__(self, old=False):
        self.calls, self.previews, self.old = [], {}, old

    def json(self, method, url, headers=None, body=None, timeout=0, **k):
        path = url.removeprefix("http://p")
        self.calls.append((method, path, body))
        if path.startswith("/v1/files") and method in ("POST", "PUT"):
            fid = "f_new" if method == "POST" else path.split("?")[0].rsplit("/", 1)[1]
            self.previews.pop(fid, None)
            return 200, {"id": fid, "url": f"http://p/f/{fid}", "size": 1, "expires_at": None}
        return 200, None

    def raw(self, method, url, headers=None, body=None, timeout=0, limit=None, **k):
        path = url.removeprefix("http://p")
        self.calls.append((method, path, body))
        if self.old:
            e = Refused("Not found.")
            e.status = 404
            raise e
        if path.startswith("/v1/preview-frame"):
            return 200, json.dumps({"look": "l1", "png": base64.b64encode(frame()).decode()}).encode()
        if path.endswith("/preview"):
            self.previews[path.split("/")[3]] = body
            return 200, json.dumps({"title": f"A {body['kind']} from Finance"}).encode()
        return 200, b"\x89PNG card"


@pytest.fixture
def server(proj, monkeypatch):
    s = Server()
    net.write_json(
        net.secrets_dir(proj) / "publish.json", {"url": "http://p", "workspace": "w", "token": "t"}
    )
    monkeypatch.setattr(net, "call_json", s.json)
    monkeypatch.setattr(net, "call", s.raw)
    return s


def share(proj, name, data=b"x", **k):
    f = proj / name
    f.write_bytes(data)
    return publish.share_file(proj, f, None, False, **k)


def sent(server, fid="f_new"):
    b = server.previews[fid]
    return b, (Image.open(io.BytesIO(base64.b64decode(b["image"]))) if "image" in b else None)


def test_a_photo_gets_a_preview_by_default_without_its_name_or_metadata(proj, server):
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"
    exif.get_ifd(0x8825)[1] = "N"
    r = share(proj, "Anna passport.jpg", photo(exif=exif))
    body, im = sent(server)
    assert (body["kind"], im.size, im.format) == ("photo", (W, H), "JPEG")
    raw = base64.b64decode(body["image"])
    assert b"Exif" not in raw and b"SecretCam" not in raw and len(raw) <= linkpreview.MAX_IMAGE
    assert set(body) == {"kind", "image", "look"} and "passport" not in json.dumps(body)  # no name, no text
    assert r["preview"]["on"] is True and r["preview"]["title"] == "A photo from Finance"
    assert (proj / r["preview"]["file"]).read_bytes() == raw  # what the helper puts on the ticket
    # the original's metadata stays in the encrypted file (sent piece by piece: publish.Sealed)
    blob = b"".join(next(b for m, p, b in server.calls if m == "POST"))
    assert b"SecretCam" in publish.decrypt(blob, publish.b64u_decode(r["link"].split("#k=")[1]))[1]


def test_a_photo_is_turned_the_way_it_was_taken(proj, server):
    im = Image.new("RGB", (600, 1200), "red")
    im.paste("blue", (0, 0, 300, 1200))  # left half; orientation 6 turns the left side up
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    im.save(out, "JPEG", exif=exif)
    share(proj, "a.jpg", out.getvalue())
    _, got = sent(server)
    top, bottom = got.getpixel((600, 100)), got.getpixel((600, 520))
    assert top[2] > 200 > 60 > top[0] and bottom[0] > 200 > 60 > bottom[2]


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Q3.pdf", "pdf"),
        ("b.xlsx", "spreadsheet"),
        ("n.docx", "document"),
        ("s.pptx", "presentation"),
        ("v.mp4", "video"),
    ],
)
def test_other_files_say_only_their_kind(proj, server, name, kind):
    r = share(proj, name, b"content")
    assert server.previews["f_new"] == {"kind": kind}
    assert (proj / r["preview"]["file"]).suffix == ".png"


def test_a_folder_is_a_page_and_an_unknown_file_stays_private(proj, server):
    (proj / "site").mkdir()
    (proj / "site" / "index.html").write_text("<p>hi")
    publish.share_file(proj, proj / "site", None, False)
    assert server.previews["f_new"] == {"kind": "page"}
    server.previews.clear()
    assert share(proj, "data.bin")["preview"]["on"] is False and server.previews == {}


def test_off_for_one_share_stays_off_when_it_is_replaced(proj, server):
    r = share(proj, "a.pdf", preview="off")
    assert r["preview"] == {"on": False} and server.previews == {}
    assert share(proj, "b.pdf", replace="f_new")["preview"] == {"on": False}
    assert server.previews == {}
    # asked for again: on again, and it stays on
    share(proj, "c.pdf", replace="f_new", preview_text="Now public")
    assert server.previews["f_new"] == {"kind": "pdf", "text": "Now public"}
    share(proj, "d.pdf", replace="f_new")
    assert server.previews["f_new"] == {"kind": "pdf"}
    publish.preview_off(proj, "f_new")
    assert ("DELETE", "/v1/files/f_new/preview", None) in server.calls
    assert share(proj, "e.pdf", replace="f_new")["preview"] == {"on": False}


def test_off_for_the_workspace(proj, server):
    look.set_link_previews(proj, False, by="human:o")
    assert ("PATCH", "/v1/me", {"link_previews": False}) in server.calls
    assert share(proj, "a.jpg", photo())["preview"] == {"on": False} and server.previews == {}
    with pytest.raises(Refused, match="turned off for this workspace"):
        share(proj, "a.jpg", photo(), preview="pixelate")
    with pytest.raises(Refused, match="Only a person"):
        look.set_link_previews(proj, True, by="agent:claude")
    assert look.link_previews(proj) is False and look.shared_pages(proj) is True


def test_a_mosaic_and_wrong_modes(proj, server):
    noisy = Image.effect_noise((1200, 800), 90).convert("RGB")
    out = io.BytesIO()
    noisy.save(out, "PNG")
    share(proj, "a.png", out.getvalue(), preview="pixelate")
    assert any(p == "/v1/preview-frame?mosaic=1" for _, p, _ in server.calls)
    body, im = sent(server)
    assert body["kind"] == "picture"
    tile = im.crop((50, 60, 110, 110)).convert("L").getextrema()  # inside one of the 80 x 77 tiles
    assert tile[1] - tile[0] < 12
    before = len(server.calls)
    with pytest.raises(Refused, match="not a PDF"):
        share(proj, "a.png", photo(), preview="page")
    with pytest.raises(Refused, match="pictures only"):
        share(proj, "a.pdf", preview="pixelate")
    assert len(server.calls) == before  # refused before anything left this computer


def test_a_secret_in_the_preview_text_stops_the_share(proj, server):
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    with pytest.raises(Refused) as e:
        share(proj, "a.pdf", preview_text=f"use {token}")
    assert token not in str(e.value) and server.calls == []
    with pytest.raises(Refused, match="longer than 160"):
        share(proj, "a.pdf", preview_text="x" * 161)


def test_a_broken_picture_or_an_old_server_never_breaks_the_share(proj, server):
    assert share(proj, "a.png", b"not a picture")["link"]
    assert server.previews["f_new"] == {"kind": "picture"}
    server.old = True
    r = share(proj, "b.jpg", photo())
    assert r["link"] and r["preview"]["on"] is False and "Ask your admin" in r["preview"]["why"]


def test_a_dropped_connection_or_a_hostile_picture_still_gives_the_link(proj, server, monkeypatch):
    def gone(*a, **k):
        raise ConnectionResetError

    ps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 100 100\n"
    assert share(proj, "a.png", ps)["link"] and server.previews["f_new"] == {"kind": "picture"}
    monkeypatch.setattr(linkpreview, "MAX_PIXELS", 100)
    monkeypatch.setattr(
        linkpreview, "_sips", lambda *a: pytest.fail("a refused picture went to another program")
    )
    share(proj, "b.png", photo((20, 20), "PNG"))
    assert server.previews["f_new"] == {"kind": "picture"}
    monkeypatch.setattr(net, "call", gone)
    r = share(proj, "c.pdf")
    assert r["link"] and r["preview"]["on"] is False


def test_a_frame_that_is_no_png_of_the_right_size_is_never_unpacked(monkeypatch):
    """#5909: the frame comes from the server; only a PNG of the card's size is read."""
    assert linkpreview.picture(photo(), "thumbnail", frame())
    other = photo((W, H), "BMP")
    small = photo((W, H - 1), "PNG")
    raw, load = photo((20, 20)), ImageFile.ImageFile.load

    def loaded(self):
        if self.format != "JPEG":
            pytest.fail(f"a {self.format} frame of {self.size} was unpacked")
        return load(self)

    monkeypatch.setattr(ImageFile.ImageFile, "load", loaded)
    assert linkpreview.picture(raw, "thumbnail", other) is None
    assert linkpreview.picture(raw, "thumbnail", small) is None


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS reads HEIC and PDF by itself")
def test_macos_reads_a_pdf_page_and_heic(proj, server, tmp_path, monkeypatch):
    import subprocess

    out = io.BytesIO()
    Image.new("RGB", (620, 877), "#c02020").save(out, "PDF")
    share(proj, "a.pdf", out.getvalue(), preview="page")
    body, im = sent(server)
    r, g, b = im.getpixel((600, 300))
    assert body["kind"] == "pdf" and r > 150 and g < 80 and b < 80
    (tmp_path / "in.png").write_bytes(photo(fmt="PNG"))
    heic = tmp_path / "x.heic"
    made = subprocess.run(
        ["/usr/bin/sips", "-s", "format", "heic", str(tmp_path / "in.png"), "--out", str(heic)],
        capture_output=True,
    )
    if made.returncode or not heic.exists():
        pytest.skip("this Mac cannot write HEIC")
    share(proj, "x.heic", heic.read_bytes())
    body, im = sent(server)
    assert body["kind"] == "photo" and im.getpixel((600, 300))[2] > 90
    monkeypatch.setattr(linkpreview, "MAX_PIXELS", 100)  # too big: read from its header, never unpacked
    share(proj, "x.heic", heic.read_bytes())
    assert server.previews["f_new"] == {"kind": "photo"}


def test_the_command_says_what_chats_show(proj, run, server):
    from orch import addons  # noqa: F401 - publish is on in this workspace

    (proj / "Q3.pdf").write_bytes(b"x")
    run("addon", "add", "publish", "--yes")
    code, out, err = run("publish", "file", "Q3.pdf")
    assert code == 0, err
    assert 'not encrypted: "A pdf from Finance"' in out and "orch publish preview f_new --off" in out
    code, out, _ = run("publish", "file", "Q3.pdf", "--no-preview")
    assert "only that it is a private file" in out
    code, out, _ = run("publish", "preview", "f_new", "--off")
    assert code == 0 and "may keep it" in out
    assert json.loads(run("look", "link-previews", "--json")[1]) == {"on": True}


def test_the_publish_page_offers_to_remove_a_preview_and_passes_its_contract(proj, monkeypatch):
    jsonschema = pytest.importorskip("jsonschema")
    schema = Path(__file__).resolve().parents[2] / "contracts" / "addon-view.schema.json"
    files = [
        {"id": f"f_{i}", "name": f"{i}.pdf", "expires_at": None, "preview": p}
        for i, p in enumerate(("pdf", None))
    ]
    monkeypatch.setattr(net, "load_service", lambda *a: {})
    monkeypatch.setattr(publish, "list_all", lambda *a, **k: {"files": files, "apps": []})
    v = publish.view(proj)
    jsonschema.validate(v, json.loads(schema.read_text(encoding="utf-8")))
    ops = [
        [a["action"]["op"] for a in i["actions"]]
        for b in v["blocks"]
        if b["type"] == "list"
        for i in b["items"]
    ]
    assert sorted("link.unpreview" in o for o in ops) == [False, True]


def test_a_mosaic_stays_a_mosaic_when_the_file_is_replaced(proj, server):
    share(proj, "a.jpg", photo(), preview="pixelate")
    server.calls.clear()
    share(proj, "b.jpg", photo(), replace="f_new")
    assert any(p == "/v1/preview-frame?mosaic=1" for _, p, _ in server.calls)
    share(proj, "c.pdf", replace="f_new")  # another kind: only its kind
    assert server.previews["f_new"] == {"kind": "pdf"}
    server.calls.clear()
    share(proj, "d.jpg", photo(), replace="f_new")  # a picture again: still the mosaic
    assert any(p == "/v1/preview-frame?mosaic=1" for _, p, _ in server.calls)


def test_a_server_cannot_choose_where_the_picture_is_kept(proj):
    for ident, data in (("../../x", b"\xff\xd8"), ("f_/../x", b"\xff\xd8"), ("f_ok", b"#!/bin/sh")):
        with pytest.raises(ValueError):
            linkpreview._keep(proj, ident, data)
    assert not (proj / ".orch" / "run" / "previews").exists()
