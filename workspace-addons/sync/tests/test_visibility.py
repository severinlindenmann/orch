import urllib.error

import pytest

from orch_sync import visibility
from orch_sync.visibility import _anonymous_read as REAL_READ
from orch_sync.visibility import _github_api as REAL_API
from orch_sync.visibility import remote_visibility

# imported before conftest swaps the seams for no-network stand-ins: the module's own functions


@pytest.fixture
def real_api(monkeypatch):
    monkeypatch.setattr(visibility, "_github_api", REAL_API)
    return visibility


@pytest.mark.parametrize(
    "status, expected",
    [(200, "public"), (404, "unknown"), (403, "unknown"), (429, "unknown"), (None, "unknown")],
)
def test_visibility_stub(monkeypatch, real_api, status, expected):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def open_url(request, timeout):
        assert request.full_url == "https://api.github.com/repos/owner/repository"
        assert timeout <= 5
        if status is None:
            raise TimeoutError
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "", {}, None)
        response = Response()
        response.status = status
        return response

    monkeypatch.setattr("urllib.request.urlopen", open_url)
    assert real_api.remote_visibility("https://github.com/owner/repository.git") == expected


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://github.com/owner/repository.git", ("github.com", ["owner", "repository"])),
        ("git@github.com:owner/repository.git", ("github.com", ["owner", "repository"])),
        ("ssh://git@github.com/owner/repository", ("github.com", ["owner", "repository"])),
        (
            "ssh://git@GitLab.example.org:2222/group/sub/repo.git",
            ("gitlab.example.org", ["group", "sub", "repo"]),
        ),
        ("git@codeberg.org:owner/repo", ("codeberg.org", ["owner", "repo"])),
        ("/srv/git/repo.git", None),
        ("file:///srv/git/repo.git", None),
        ("git@github.com:owner", None),
        ("git@github.com:owner/../x", None),
        ("http://github.com/owner/repository", None),
        ("", None),
    ],
)
def test_every_typed_address_form_is_read(url, expected):
    assert visibility.https_form(url) == expected


@pytest.mark.parametrize(
    "url", ["git@github.com:owner/repository.git", "ssh://git@github.com/owner/repository"]
)
def test_ssh_forms_of_github_ask_the_same_api(monkeypatch, url):
    asked = []
    monkeypatch.setattr(visibility, "_github_api", lambda parts: asked.append(parts) or "public")
    assert remote_visibility(url) == "public" and asked == [["owner", "repository"]]


@pytest.mark.parametrize("answer", [None, "unknown"])
def test_a_rate_limited_api_falls_back_to_an_anonymous_read(monkeypatch, answer):
    reads = []
    monkeypatch.setattr(visibility, "_github_api", lambda parts: answer)
    monkeypatch.setattr(visibility, "_anonymous_read", lambda address: reads.append(address) or True)
    result = remote_visibility("git@github.com:owner/repository.git")
    if answer is None:  # no answer (403/429, network): git decides
        assert result == "public" and reads == ["https://github.com/owner/repository.git"]
    else:  # a 404 answer stands: private or missing
        assert result == "unknown" and reads == []


def test_other_hosts_are_probed_anonymously(monkeypatch):
    reads = []
    monkeypatch.setattr(visibility, "_anonymous_read", lambda address: reads.append(address) or True)
    assert remote_visibility("git@gitlab.example.org:group/repo.git") == "public"
    assert reads == ["https://gitlab.example.org/group/repo.git"]
    monkeypatch.setattr(visibility, "_anonymous_read", lambda address: False)
    assert remote_visibility("ssh://git@gitlab.example.org/group/repo.git") == "unknown"


def test_the_anonymous_read_uses_no_credential_and_answers_false_offline(monkeypatch):
    from orch_sync import repo

    calls = []

    def fake_git(root, *args, **kw):
        calls.append(args)
        if args[0] == "ls-remote":
            raise repo.Refused("offline")

    monkeypatch.setattr(repo, "git", fake_git)
    assert REAL_READ("https://example.org/o/r.git") is False
    assert ("ls-remote", "https://example.org/o/r.git", "HEAD") in calls  # a typed address: never origin
