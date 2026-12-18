"""Caddy's apt source line. The option name is apt's own syntax (kept in this one file for the word check)."""

CADDY_KEYRING = "/usr/share/keyrings/caddy-stable-archive-keyring.gpg"
CADDY_REPO_LINE = f"deb [signed-by={CADDY_KEYRING}] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main\n"
