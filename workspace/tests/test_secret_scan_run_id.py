"""ORCH-6622: a run id is random letters. One that holds "pw" or "key" is no password label, so the call
number after it (`r_pw4xq26r:1`, the helper spend log) is no password; a real value after it still is."""

import pytest

from orch import secretscan

VALUE = "hunter2" + "xyz"  # a made-up password, built at run time


@pytest.mark.parametrize("rid", ["r_pw4xq26r", "r_pin7abcd", "r_pwd8abcd", "r_key9abcd"])
@pytest.mark.parametrize(
    "line",
    [
        '{{"t":"2026-12-29T00:45:06Z","id":"{rid}:1","account":"Claude credit","usd":0.42}}',
        "the call ({rid}:12)",
        '["{rid}:2", "x"]',
        "{rid}:3",
    ],
)
def test_a_run_id_with_its_call_number_is_no_secret(rid, line):
    text = line.format(rid=rid)
    assert secretscan.find(text) == []
    assert secretscan.find(text, shape=True) == []


@pytest.mark.parametrize(
    "text",
    [
        "r_pw4xq26r: " + VALUE,
        "r_pw4xq26r:" + VALUE,
        "r_pw4xq26r=1",
        "r_pw4xq26r: 1",
        "r_pw4xq26r:48213377",
        "r_pw4xq26r:1 " + "password=" + VALUE,
        "db_pw:1",
        "r_pw:1",
        "r_password:1," + VALUE,
        "r_password:99." + VALUE,
        "r_apitoken:7 " + VALUE,
    ],
)
def test_a_password_next_to_such_a_name_is_still_found(text):
    assert [h["kind"] for h in secretscan.find(text)] == ["secret-value"]
