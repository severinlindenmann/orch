"""ORCH-6478, #6430: a value after a name with a type (`api_token: str = ...`) passed a text, though the same
line without the type was refused. Secret-looking values are built at run time."""

import time

import pytest

from orch import secretscan

VALUE = "ab3cd" + "9ef2gh"  # a made-up value: 11 letters and digits
D3 = '"' * 3
TYPES = [
    "str",
    "Optional[str]",
    "typing.Optional[str]",
    "str | None",
    "Final[str]",
    "bytes",
    "SecretStr",
    "string",
]


def _text(line: str) -> list[dict]:
    return secretscan.find(line, strict=False, shape=True)


@pytest.mark.parametrize("kind", TYPES)
@pytest.mark.parametrize("name", ["api_token", "db_password", "client_secret"])
def test_a_value_after_a_name_with_a_type_is_found(name, kind):
    for value in (f'"{VALUE}"', f"'{VALUE}'", D3 + VALUE + D3, VALUE):
        assert _text(f"{name}: {kind} = {value}"), (kind, value[:3])
    block = f"{name}: {kind} = {D3}\n{VALUE}\n{D3}"
    assert 2 in [h["line"] for h in _text(block)]


@pytest.mark.parametrize(
    "line",
    [
        'api_token: str = ""',
        'api_token: str = "changeme"',
        'api_token: str = "API_TOKEN"',
        'api_token: str = os.environ["API_TOKEN"]',
        "api_token: str = settings.token",
        "token: str = make_token()",
        "token: str | None = None",
        "token: string (required) = the login",
        "def f(token: str = '', n: int = 3):",
    ],
)
def test_a_type_with_no_value_after_it_passes(line):
    assert not _text(line)


def test_a_long_line_stays_fast():
    for line in ("token: Optional[" * 4000, "token: str | " * 4000):
        start = time.monotonic()
        _text(line)
        assert time.monotonic() - start < 5
