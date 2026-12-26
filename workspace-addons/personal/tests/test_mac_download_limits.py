"""The real HTTP reader bounds Mac blobs before buffering them, including error responses."""

import hashlib
import io
import urllib.error

import pytest
from orch import net

from orch_personal import mac
from orch_personal import maccrypto as mc


class Response(io.BytesIO):
    status = 200

    def __init__(self, data):
        super().__init__(data)
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        assert size >= 0, "HTTP bodies must have a read bound"
        return super().read(size)


@pytest.mark.parametrize("error", [False, True])
def test_download_stops_at_declared_size(monkeypatch, tmp_path, error):
    response = Response(b"x" * 1000)
    monkeypatch.setattr(mac._relay(), "_cfg", lambda root: {"url": "https://relay.invalid"})
    monkeypatch.setattr(net, "auth_headers", lambda cfg: {})

    def open_response(*args):
        if error:
            raise urllib.error.HTTPError("https://relay.invalid", 500, "error", {}, response)
        return response

    monkeypatch.setattr(net, "_open", open_response)
    with pytest.raises((mc.Bad, mac._Later)):  # nothing of it is used
        mac._sealed_bytes(tmp_path, {"blob_id": "b_0123456789abcdef", "size": 100, "sha256": "0" * 64})
    assert response.read_sizes == [101]
    assert response.closed


@pytest.mark.parametrize("size", [True, -1, 0, "100", 25 * 1024 * 1024 + 86])
def test_invalid_declared_size_never_downloaded(monkeypatch, tmp_path, size):
    def no_fetch(*args):
        pytest.fail("invalid size reached HTTP")

    monkeypatch.setattr(mac, "_fetch_blob", no_fetch)
    with pytest.raises(mc.Bad, match="sealed.size"):
        mac._sealed_bytes(tmp_path, {"blob_id": "b_0123456789abcdef", "size": size, "sha256": "0" * 64})


def test_bounded_download_still_checks_size_and_digest(monkeypatch, tmp_path):
    raw = b"x" * 100
    monkeypatch.setattr(mac, "_fetch_blob", lambda root, bid, size: raw)
    reference = {"blob_id": "b_0123456789abcdef", "size": 100, "sha256": hashlib.sha256(raw).hexdigest()}
    assert mac._sealed_bytes(tmp_path, reference) == raw
    for change in ({"size": 101}, {"sha256": "0" * 64}):
        with pytest.raises(mc.Bad, match="mismatch"):
            mac._sealed_bytes(tmp_path, reference | change)
