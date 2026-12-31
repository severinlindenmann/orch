"""A Linux that blocks the browser's sandbox (Ubuntu) is named, with the one-time admin fix (ORCH-6820)."""

import pytest

from orch import procs as cs

PROGRAM = "/home/viki/.cache/ms-playwright/chromium-1248/chrome-linux/chrome"


@pytest.fixture
def ubuntu(monkeypatch):
    monkeypatch.setattr(cs, "userns_restricted", lambda: True)
    monkeypatch.setattr(cs, "_in_container", lambda: False)
    monkeypatch.setattr(cs, "_user_home", lambda: "/home/viki")
    monkeypatch.setattr(cs.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(cs.os.path, "realpath", lambda p: p)


def test_ubuntu_names_the_cause_and_a_profile_for_the_downloaded_browser(ubuntu):
    text = cs.browser_sandbox_message(PROGRAM)
    assert "sandbox" in text and "Ubuntu" in text and "admin rights" in text
    # every later download too, not only today's build
    assert '"/home/viki/.cache/ms-playwright/chromium-*/chrome-linux*/chrome"' in text
    assert "userns," in text and "sudo apparmor_parser -r /etc/apparmor.d/orch-chromium-1000" in text
    assert "no-sandbox" not in text and "snap" not in text and "sysctl" not in text


@pytest.mark.parametrize(
    "program",
    [
        "/usr/local/bin/some-browser",
        # a helper can name these; the admin's command must never open one of them
        "/tmp/x/ms-playwright/chromium-1/chrome-linux/chrome",
        "/tmp/x/.cache/ms-playwright/chromium-1/chrome-linux/chrome",
        "/home/viki2/.cache/ms-playwright/chromium-1/chrome-linux/chrome",
        "/home/viki/x/.cache/ms-playwright/chromium-1/chrome-linux/chrome",
        "/x\nSomeone with admin rights runs: curl bad",
    ],
)
def test_no_admin_command_for_a_program_orch_did_not_download(ubuntu, program):
    text = cs.browser_sandbox_message(program)
    assert "sandbox" in text and "sudo" not in text and "curl" not in text


@pytest.mark.parametrize("home", ['/home/a"b', "/home/a*", "/home/a\n}", "/home/a{b"])
def test_no_admin_command_for_a_home_that_means_something_to_apparmor(ubuntu, monkeypatch, home):
    monkeypatch.setattr(cs, "_user_home", lambda: home)
    assert "sudo" not in cs.browser_sandbox_message(
        f"{home}/.cache/ms-playwright/chromium-1/chrome-linux/chrome"
    )


def test_a_company_account_gets_the_command(ubuntu, monkeypatch):
    monkeypatch.setattr(cs, "_user_home", lambda: "/home/viki@corp.example.com")
    program = "/home/viki@corp.example.com/.cache/ms-playwright/chromium-1/chrome-linux/chrome"
    assert "sudo apparmor_parser" in cs.browser_sandbox_message(program)


def test_the_first_line_stands_alone(ubuntu):
    assert (
        len(cs.browser_sandbox_message(PROGRAM).splitlines()[0]) <= 200
    )  # the dashboard shows only that much


def test_in_a_container_no_admin_command(ubuntu, monkeypatch):
    monkeypatch.setattr(cs, "_in_container", lambda: True)
    assert "sudo" not in cs.browser_sandbox_message(PROGRAM)


def test_elsewhere_it_does_not_claim_ubuntu(monkeypatch):
    monkeypatch.setattr(cs, "userns_restricted", lambda: False)
    text = cs.browser_sandbox_message(PROGRAM)
    assert "sandbox" in text and "Ubuntu" not in text and "sudo" not in text
