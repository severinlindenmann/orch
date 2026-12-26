# Contributing to orch

Thanks for looking. orch is a prototype that is used every day, so small, tested changes land best. You do not need
to run orch, a server or a phone to work on most of it.

## Ways to help

- **Try it and tell us.** Follow the [Quick start](README.md#-quick-start). Every place where you got stuck is worth an
  issue, also when you found the way yourself.
- **Report a bug or an idea** with the [issue forms](https://github.com/severinlindenmann/orch/issues/new/choose).
- **Take a first issue:** the ones labelled
  [`good first issue`](https://github.com/severinlindenmann/orch/labels/good%20first%20issue) are small and say where to
  look. Write a comment that you take it.
- **Build an add-on.** It lives in your own repository and needs no change here: see [Write an add-on](#write-an-add-on).

Many issues are notes by the agents that build orch. They are real, but written for insiders. Start with the first
issues, or ask on any other one.

**A security problem?** Do not put the details in a public issue. Write to the address on the
[maintainer's GitHub profile](https://github.com/severinlindenmann).

## Before you write code

- For anything larger than a small fix, open an issue first. orch says no to a lot to stay simple.
- [`AGENTS.md`](AGENTS.md) holds the rules, for people and for agents. The three that matter most for a first change:
  the `orch` command works with no add-on and no server; one way to do a thing, not two; plain words on every screen
  ([the word list](docs/wording.md)).

## Build and test

You need [uv](https://docs.astral.sh/uv/) and git. Rust is only needed for `relay/` and `publish/`, Node for the
dashboard click-throughs.

```sh
git clone https://github.com/<you>/orch && cd orch      # your fork; it opens on develop
git switch -c my-fix
```

Run the tests of the part you change, not all of them. If you use orch yourself, give the tests a home of their own,
so they never touch your real one:

```sh
cd workspace
mkdir -p ~/.orch-test
T=$(mktemp -d ~/.orch-test/run.XXXX)
env -i PATH="$PATH" HOME="$T" ORCH_HOME="$T/orch" ORCH_HOME_STRICT=1 uv run pytest -q tests/test_init.py
uv run ruff check src tests
```

| You changed | Run |
|---|---|
| `workspace/` (the command) | `uv run pytest -q tests/<file>` in `workspace/`, as above |
| `workspace-addons/<name>/` | `uv run pytest -q` in that folder |
| `relay/`, `publish/` | `cargo test` in that folder |
| `contracts/` | `uv run --with jsonschema --with rfc3339-validator --with cryptography python contracts/validate.py` |

To try your copy as a real program, install it from the folder: `ORCH_REPO="$PWD" sh install.sh` in the top folder.
This replaces the `orch` you have installed.

## Open the pull request

1. Base it on **`develop`**. `main` is the released version.
2. Keep it to one thing, with a test that fails without your change.
3. In the text, say what changes and why, and paste the commands you ran with what came out. The other lines of the form
   are for the team: leave them if they mean nothing to you.
4. The maintainer reads it and puts it in the merge queue, which runs the full checks and merges it. You do not need
   to rebase while it waits.

Your contribution is under the project's [Apache 2.0 licence](LICENSE).

## Work written with AI

orch itself is built mostly by AI agents, so pull requests written with one are welcome. The same bar holds for
everyone:

- **Say so** in the pull request, in one line (which tool, and for what).
- **Bring proof:** the test or command you ran and its real output. "Should work" is not proof.
- **You stand behind it.** You have read the change, you can explain it, and you answer the review yourself.
- **No bulk.** No mass pull requests, no generated issues nobody checked. They are closed without a review.
- `good first issue` is kept for people who want to learn the code. Please do not send an agent to collect them.

## Write an add-on

An add-on is a small Python package that brings a command, a skill for the agent and, if you like, a dashboard page.
The quickest start is a copy of the smallest working one:

```sh
cp -r e2e/fixtures/hello-world ~/my-addon      # rename it in pyproject.toml and orch-addon.toml
cd my-project                                 # a folder where you ran orch init
orch addon add ~/my-addon
```

The short guide is in the [README](README.md#build-your-own-add-on), everything else in
[docs/workspace-addons.md](docs/workspace-addons.md) and [the contract](contracts/addon-manifest.md).

## Be kind

The [code of conduct](CODE_OF_CONDUCT.md) holds everywhere in this project.
