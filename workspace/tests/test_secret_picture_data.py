"""ORCH-3210: JPEG, GIF, WebP, HEIC and AVIF screenshots pass the secret check like PNG (#1022), text hidden
in them is still refused, and one publish refusal names every file with a secret.

The pictures in fixtures/pictures are real screenshots of orch pages (the repo's own PNG screenshots, made
retina size and saved by macOS `sips` or by Pillow); every one of them was refused by the check before this
change ("a password or secret value"). picturedata proves which bytes are coded picture data; the label rules
skip only those bytes, the token patterns and the stored-key check read every byte, and any doubt about the
file scans every byte with every rule."""

import random
from pathlib import Path

import pytest

from orch import jpegpixels, picturedata, publish, secretscan
from orch.errors import Refused

FIXTURES = Path(__file__).parent / "fixtures" / "pictures"
SHOTS = sorted(p.name for p in FIXTURES.iterdir())
JPEGS = [n for n in SHOTS if n.endswith(".jpg")]
# a progressive JPEG takes about 0.6 s to prove, so its tests run over 2 s
CASES = [pytest.param(n, marks=pytest.mark.slow) if "progressive" in n else n for n in SHOTS]
SECRET = "Hunter2!Strong"
PLAIN = f"\npassword: {SECRET}\nDB_PASS={SECRET}\n".encode()
TOKEN = "ghp_" + "Ab1Cd2Ef3Gh4Ij5Kl6Mn7Op8Qr9St0"  # built at run time


def shot(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def shared(name: str, data: bytes, root: Path) -> None:
    publish.scan_files(root, [(name, data)])


def attached(name: str, data: bytes, root: Path) -> None:
    secretscan.refuse_if_secret(data, "added file", root, name=name)


def _middle(data: bytes) -> int:
    """A byte in the middle of the biggest proven run of picture data."""
    view = picturedata.label_view(data)
    assert view is not None
    spans = jpegpixels.pixel_spans(data) if data.startswith(jpegpixels.MAGIC) else None
    if spans:
        a, z = max(spans, key=lambda s: s[1] - s[0])
        return (a + z) // 2
    return len(data) // 2  # the other formats: the coded data fills the middle of these screenshots


def test_fixtures_cover_every_format_and_several_jpeg_qualities():
    kinds = {n.rsplit(".", 1)[1] for n in SHOTS}
    assert kinds == {"jpg", "gif", "webp", "heic", "avif"}
    assert len(JPEGS) >= 3 and any("progressive" in n for n in JPEGS)


@pytest.mark.parametrize("name", CASES)
def test_the_old_check_refused_the_screenshot(name):
    """What publish.scan_files did before: every reading of the whole file with every rule."""
    data = shot(name)
    assert any(secretscan.find(t, None, strict=False, shape=True) for t in secretscan._views(data)), name


@pytest.mark.parametrize("name", CASES)
def test_a_plain_screenshot_is_shared_and_attached(name, tmp_path):
    data = shot(name)
    assert picturedata.label_view(data) is not None
    shared(name, data, tmp_path)
    attached(name, data, tmp_path)
    shared("renamed.txt", data, tmp_path)  # the format comes from the bytes, not the name


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("planted", [PLAIN, PLAIN.decode().encode("utf-16-le")], ids=["utf8", "utf16"])
def test_text_written_into_the_picture_data_is_refused(name, planted, tmp_path):
    data = shot(name)
    at = _middle(data)
    bad = data[:at] + planted + data[at + len(planted) :]
    for scan in (shared, attached):
        with pytest.raises(Refused) as e:
            scan(name, bad, tmp_path)
        assert SECRET not in str(e.value)


@pytest.mark.parametrize("name", CASES)
def test_a_token_inside_the_picture_data_is_refused(name, tmp_path):
    data = shot(name)
    at = _middle(data)
    planted = f" {TOKEN} ".encode()  # a word of its own, as in any text
    bad = data[:at] + planted + data[at + len(planted) :]
    for scan in (shared, attached):
        with pytest.raises(Refused):
            scan(name, bad, tmp_path)


@pytest.mark.parametrize("name", CASES)
def test_text_after_the_picture_is_refused(name, tmp_path):
    bad = shot(name) + PLAIN
    assert picturedata.label_view(bad) is None
    for scan in (shared, attached):
        with pytest.raises(Refused):
            scan(name, bad, tmp_path)


def test_a_secret_in_a_jpeg_comment_is_refused(tmp_path):
    data = shot(JPEGS[0])
    body = b"note " + PLAIN
    comment = b"\xff\xfe" + (len(body) + 2).to_bytes(2, "big") + body
    bad = data[:2] + comment + data[2:]
    assert picturedata.label_view(bad) is not None  # still a proven picture: the comment is not picture data
    for scan in (shared, attached):
        with pytest.raises(Refused):
            scan("shot.jpg", bad, tmp_path)


@pytest.mark.parametrize("magic", [jpegpixels.MAGIC, b"GIF89a", b"RIFF\0\0\0\0WEBP", b"\0\0\0\x18ftypheic"])
def test_text_with_a_picture_header_is_refused(magic, tmp_path):
    bad = magic + b"\0" * 32 + PLAIN * 40
    assert picturedata.label_view(bad) is None
    for scan in (shared, attached):
        with pytest.raises(Refused):
            scan("shot.jpg", bad, tmp_path)


@pytest.mark.parametrize("name", CASES)
def test_a_cut_or_damaged_picture_gets_no_proof_and_never_raises(name):
    data = shot(name)
    for cut in (len(data) // 2, len(data) - 1):
        assert picturedata.label_view(data[:cut]) is None, cut
    rng = random.Random(3210)
    for _ in range(25):
        m = bytearray(data[: rng.randrange(2, 4000)])
        for _ in range(rng.randrange(1, 12)):
            m[rng.randrange(len(m))] = rng.randrange(256)
        picturedata.label_view(bytes(m))  # never raises


def test_two_jpegs_in_one_file_are_proven_but_not_three_times_more():
    """A multi-picture file (a photo and its gain map) is whole JPEGs back to back, up to MAX_PICTURES."""
    data = shot(JPEGS[0])
    assert jpegpixels.pixel_spans(data + data)
    assert not jpegpixels.pixel_spans(data * (jpegpixels.MAX_PICTURES + 1))


def test_a_jpeg_with_restart_markers_out_of_order_gets_no_proof():
    data = shot(next(n for n in JPEGS if "restart" in n))
    i = data.index(b"\xff\xd1")
    assert jpegpixels.pixel_spans(data)
    assert not jpegpixels.pixel_spans(data[:i] + b"\xff\xd2" + data[i + 2 :])


# --- one refusal lists every file (ORCH-3210) ---


def test_one_refusal_names_every_file_with_a_secret(tmp_path):
    items = [
        ("a.txt", b"hello\n"),
        ("b.env", f"DB_PASS={SECRET}\n".encode()),
        ("c.md", f"one\npassword: {SECRET}\nAPI_KEY={SECRET}x\n".encode()),
        ("d.txt", f"x\ny\n{TOKEN}\n".encode()),
    ]
    with pytest.raises(Refused) as e:
        publish.scan_files(tmp_path, items)
    msg = str(e.value)
    assert msg.startswith("Nothing was shared: 3 files have a secret. ")
    assert "'b.env': " in msg and "'c.md': " in msg and "on line 2 (and 1 more)" in msg and "'d.txt': " in msg
    assert "'a.txt'" not in msg and SECRET not in msg and TOKEN not in msg
    assert msg.endswith("Remove them from the files and share again.")


def test_a_refusal_for_one_file_reads_as_before(tmp_path):
    with pytest.raises(Refused) as e:
        publish.scan_files(tmp_path, [("a.txt", b"x\n"), ("b.env", f"DB_PASS={SECRET}\n".encode())])
    assert str(e.value) == (
        "Nothing was shared: 'b.env' has a password or secret value on line 1. "
        "Remove it from the file and share again."
    )


def test_a_long_list_counts_the_files_it_does_not_name(tmp_path):
    items = [(f"f{i:02}.env", f"DB_PASS={SECRET}\n".encode()) for i in range(publish.LIST_FILES + 3)]
    with pytest.raises(Refused) as e:
        publish.scan_files(tmp_path, items, "site", "app")
    msg = str(e.value)
    assert f"{publish.LIST_FILES + 3} files have a secret" in msg and "; and 3 more files." in msg
    assert "'f19.env'" in msg and "'f20.env'" not in msg
    assert "orch publish env set site NAME" in msg and "Then remove them from the files" in msg


def test_a_huge_item_count_in_a_heic_is_no_proof_and_quick():
    """A forged iloc count (2**32 - 1 items) must not make the walk loop for minutes."""
    import time

    data = bytearray(shot("shot.heic"))
    at = data.index(b"iloc") + 4
    version = data[at]
    count_at = at + 4 + 2
    width = 4 if version == 2 else 2
    data[count_at : count_at + width] = b"\xff" * width
    t = time.monotonic()
    assert picturedata.label_view(bytes(data)) is None
    assert time.monotonic() - t < 1


def test_a_heic_item_table_with_empty_fields_is_no_proof_and_quick():
    """Field sizes of 0 keep the walk on the same byte: the extent count over all items is capped."""
    import time

    data = bytearray(shot("shot.heic"))
    at = data.index(b"iloc") + 4
    width = 4 if data[at] == 2 else 2
    data[at + 4 : at + 6] = b"\x00\x00"  # offset, length, base offset and index sizes 0
    data[at + 6 : at + 6 + width] = (picturedata.MAX_PARTS).to_bytes(width, "big")
    t = time.monotonic()
    assert picturedata.label_view(bytes(data)) is None
    assert time.monotonic() - t < 1
