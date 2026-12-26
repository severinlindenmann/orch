# Try orch: a guide for first testers

Thank you for trying orch. It gives your AI agent tickets with tasks, and a task only counts as done with evidence: a
file, a test run, a pull request. When a decision is yours, the agent asks you on the ticket.

orch is a prototype. Things will go wrong, and those are what we want to hear about most.

**Time:** about 30 minutes on the first day, and a short look back a week later.

## Before you start

- A Mac, a Linux or a Windows computer. On a Mac, have [Homebrew](https://brew.sh): the installer uses it to get tmux.
- [Claude Code](https://code.claude.com/docs), installed and signed in. Codex, Copilot or another command works too, but
  Claude Code is what orch is used with every day. Your agent uses your own subscription or credit, as it always does.
- A folder with something real in it that you could afford to lose. Take a copy, or use git. **orch is not a sandbox:**
  the agent works in that folder with your rights. Leave out customer data and passwords.

## Day 1

1. **Look at the clock,** then follow the [Quick start](../README.md#-quick-start), in the folder you picked. Do not ask us for help at first: the
   place where you get stuck is the finding.
2. **Give your agent one small, real piece of work,** in a normal sentence. For example: "Put the notes in this folder
   together into one summary. Ask me which title to use."
3. **Watch the dashboard** (`orch start` opens it). Answer the question when it comes.
4. **Open the evidence** on the finished ticket. Does it show that the work is done? If not, send it back.
5. **Look at the clock again** and write down how long the first finished ticket took.

Stuck for more than ten minutes? Stop there and tell us. That is a full result, not a failed test.

## In the week after

Use orch for your own work when it fits, and leave it when it does not. Both tell us something. Then answer one more
question: did you come back to it, and why or why not?

## Tell us

**[Fill in the short form](https://github.com/severinlindenmann/orch/discussions/new?category=show-and-tell)** on GitHub.
Only the first question is required. It is public, so leave out names, customer data and keys. Check pasted
terminal text for your user name and folder names.

- **You would rather not write in public?** Answer the person who invited you, with the same questions.
- **One clear bug?** [Open an issue](https://github.com/severinlindenmann/orch/issues/new/choose), with what `orch doctor`
  says (look through it first: it can show folder names).
- **A security problem?** Not in public: use **Report a vulnerability** in the
  [Security tab](https://github.com/severinlindenmann/orch/security).

`orch report problem "..."` writes a note in your own folder. It does not reach us by itself.

## Stop or leave

- `orch pause` stops everything that starts by itself; `orch resume` turns it back on.
- `orch uninstall`, run in your folder, takes orch out of it. Your tickets stay in `.orch/`; delete that folder if you
  do not want them.
- `uv tool uninstall orch-workspace` then removes orch from the computer.
