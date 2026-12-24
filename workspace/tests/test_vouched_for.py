"""orch.pagesession.vouched_for: whose word an add-on page server behind the dashboard takes (ORCH-4975)."""

import pytest

from orch import pagesession as ps

KEY = "workspace-vouch-key-" + "k" * 30


@pytest.fixture
def read(monkeypatch, tmp_path):
    monkeypatch.setattr(ps, "vouch_key", lambda root, create=False: KEY)
    return ps.read_vouch_key(tmp_path)


def test_a_read_takes_either_word_and_an_action_only_the_persons(read, tmp_path):
    person, reader = {ps.VOUCH_HEADER: KEY}, {ps.READ_VOUCH_HEADER: read}
    assert ps.vouched_for(tmp_path, person) and ps.vouched_for(tmp_path, person, act=True)
    assert ps.vouched_for(tmp_path, reader) and not ps.vouched_for(tmp_path, reader, act=True)


def test_no_word_a_wrong_one_or_one_in_the_other_header_is_nobody(read, tmp_path):
    for headers in (
        {},
        {ps.VOUCH_HEADER: "", ps.READ_VOUCH_HEADER: ""},
        {ps.VOUCH_HEADER: "wörd", ps.READ_VOUCH_HEADER: "word"},
        {ps.VOUCH_HEADER: read},
        {ps.READ_VOUCH_HEADER: KEY},
    ):
        assert not ps.vouched_for(tmp_path, headers), headers


def test_before_the_dashboard_made_the_key_nobody_is_vouched_for(monkeypatch, tmp_path):
    monkeypatch.setattr(ps, "vouch_key", lambda root, create=False: None)
    assert not ps.vouched_for(tmp_path, {ps.VOUCH_HEADER: "", ps.READ_VOUCH_HEADER: ""})
    assert not ps.vouched_for(tmp_path, {ps.VOUCH_HEADER: "None"})
