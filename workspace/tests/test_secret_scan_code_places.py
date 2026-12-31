"""A place in orch's own code, as its logs and reports name it (`cli_secret:_scan`), is no `name: value`
secret when it is saved or sent. Only a function orch really has in that module passes; anything else is
judged as before. `orch secret scan` and the phone view keep the full rule."""

import pytest

from orch import secretscan


def kinds(text: str) -> list[str]:
    return [f["kind"] for f in secretscan.find(text, None, strict=False, shape=True)]


@pytest.mark.parametrize(
    "line",
    [
        "cli_secret:_scan",
        "cli_secret:_scan:390",
        "raised in cli_secret:_scan",
        "`cli_secret:_scan`",
        "cli_secret.py:_scan",
        "orch.cli_secret:_scan",
        "cli_secret:_scan: 23x",
        "secretscan:refuse_if_secret:241",
        "secretscan:refuse_if_secret.",
        "secretrun:run:12, keystore:all_needles",
        '"at": "cli_secret:_scan"',
    ],
)
def test_a_place_in_orchs_code_passes(line):
    assert kinds(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "cli_secret:hunter2Xy77Qq",  # no such function
        "cli_secret:_scan2Xy77Qq",
        "my_secret:_scan",  # no such module
        "password:_scan",
        "cli_secret: _scan",  # a space: a label and its value
        'cli_secret:"_scan"',  # quoted: a value
        "cli_secret=_scan",
        "cli_secret:_scan.hunter2Xy77Qq",  # something glued on
        "cli_secret:_scan!Xy77Qq",
        "cli_secret:_scan-hunter2",
        "CLI_SECRET:_scan",  # also on a disk that does not tell the case apart
        # the function's name is a label itself, with its value
        "runtoken:ticket_key: Zk8vQ2mT9xLp4RwB7nYc",
        "runtoken:ticket_key: Zk8vQ2mT9xLp4RwB7nYc from the log",
        "`cli_secret:keys`: hunter2Xy77Qq",
        "secretscan:refuse_if_secret = hunter2Xy77Qq",
        'signkey:public_key = "Zk8vQ2mT9xLp4RwB7nYc"',
        # a value after the place
        "mcpoauth:_token_call: returned Zk8vQ2mT9xLp4RwB7nYc",
        "cli_secret:_scan Zk8vQ2mT9xLp4RwB7nYc",
        "cli_secret:_scan password hunter2Xy77Qq",
        "cli_secret:_scan = hunter2Xy77Qq",
        "cli_secret:_scan:12: Zk8vQ2mT9xLp4RwB7nYc",
    ],
)
def test_anything_else_is_judged_as_before(line):
    assert kinds(line) == ["secret-value"]


def test_a_secret_beside_a_code_place_is_still_found():
    assert kinds("cli_secret:_scan password = hunter2Xy77Qq") == ["secret-value"]
    assert kinds("cli_secret:_scan:390\npassword: hunter2Xy77Qq") == ["secret-value"]


def test_the_full_rule_of_the_scan_and_the_phone_is_unchanged():
    assert [f["kind"] for f in secretscan.find("cli_secret:_scan", None, strict=False)] == ["secret-value"]
