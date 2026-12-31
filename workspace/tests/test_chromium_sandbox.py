"""A Linux that blocks the browser's sandbox (Ubuntu) is named, with the one-time admin fix (ORCH-6820)."""

import os

import pytest

from orch import chromium_sandbox as cs

PROGRAM = "/home/viki/.cache/ms-playwright/chromium-1248/chrome-linux/chrome"
SAID = "[1:1:FATAL:zygote_host_impl_linux.cc(128)] No usable sandbox! If you are running on Ubuntu 23.10+"


@pytest.fixture
def ubuntu(monkeypatch):
    monkeypatch.setattr(cs, "_restricted", lambda: True)
    monkeypatch.setattr(cs.os.path, "realpath", lambda p: p)


def test_ubuntu_names_the_cause_and_a_profile_for_the_downloaded_browser(ubuntu):
    text = cs.message(PROGRAM)
    assert "sandbox" in text and "Ubuntu" in text and "admin rights" in text
    # every later download too, not only today's build
    assert '"/home/viki/.cache/ms-playwright/chromium-*/chrome-linux*/chrome"' in text
    assert "userns," in text and "sudo apparmor_parser -r /etc/apparmor.d/orch-chromium" in text
    assert "no-sandbox" not in text and "snap" not in text and "sysctl" not in text


@pytest.mark.parametrize(
    "program",
    [
        "/usr/local/bin/some-browser",
        '/home/a"b/.cache/ms-playwright/chromium-1/chrome-linux/chrome',
        "/home/a*/.cache/ms-playwright/chromium-1/chrome-linux/chrome",
        "/home/a\n}/.cache/ms-playwright/chromium-1/chrome-linux/chrome",
    ],
)
def test_no_admin_command_for_a_program_orch_did_not_download(ubuntu, program):
    text = cs.message(program)
    assert "sandbox" in text and "sudo" not in text


def test_elsewhere_it_does_not_claim_ubuntu(monkeypatch):
    monkeypatch.setattr(cs, "_restricted", lambda: False)
    text = cs.message(PROGRAM)
    assert "sandbox" in text and "Ubuntu" not in text and "sudo" not in text


@pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for the browser")
@pytest.mark.parametrize(("body", "stopped"), [(f"echo '{SAID}' >&2; exit 1", True), ("exit 0", False)])
def test_the_probe_starts_the_browser_and_listens(tmp_path, monkeypatch, body, stopped):
    monkeypatch.setattr(cs, "_restricted", lambda: True)
    browser = tmp_path / "chrome"
    browser.write_text(f"#!/bin/sh\n{body}\n")
    browser.chmod(0o755)
    assert bool(cs.blocked(str(browser))) is stopped


def test_no_probe_where_nothing_is_restricted(monkeypatch):
    monkeypatch.setattr(cs, "_restricted", lambda: False)
    monkeypatch.setattr(cs.subprocess, "run", lambda *_a, **_k: pytest.fail("started a browser"))
    assert cs.blocked(PROGRAM) is None
