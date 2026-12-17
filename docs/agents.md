# Agents

orch works with the agent tool you already use. It does not care which one: Claude, Codex, Copilot, or any command you can type.
You pick one agent for the project. When orch starts work on a ticket, it starts that agent.

## Pick an agent

`orch init` looks for Claude, Codex and Copilot on your computer and asks which one to use. Not found? Pick "Other" and give a command.
You can change it any time.

```sh
$ orch agents
$ orch config get workspace.agent
```

## Use any other agent

An agent is a command. `{prompt}` is where orch puts the task.

```sh
$ orch config agent add my-agent --command "my-agent {prompt}"
$ orch config set workspace.agent my-agent
$ orch agents
```

If the tool reads the task from standard input, add `--prompt-via stdin`. If it can also run as a live session,
add `--interactive "my-agent"`.

**What a generic agent does not get.** Every run starts fresh: it does not continue the earlier conversation.
You see no live steps, and no helper, usage or permission lines. The tasks it ticks off and the questions it asks still
show up everywhere, because it talks to orch through the same `orch` commands as every other agent.

## What the agent may do without asking

```sh
$ orch config get workspace.permissions        # ask, auto (default) or full
$ orch config set workspace.permissions ask
```

`ask`: the agent asks before it edits files or runs commands. `auto`: it works on its own and the tool checks risky
steps. `full`: it never asks. An agent orch has no setting for ignores this. It applies the next time an agent starts.

Codex has no way to ask while orch runs it, so every mode starts it with write access to this folder only (no network,
no other folders), never wider; if your own Codex config says read-only, that stays and orch says so at the start.
Copilot runs on its own (autopilot, no questions) and passes the ticket's model as Copilot's own (Opus, Sonnet or
Haiku 5.5; Fable keeps Copilot's default). At `ask` it may run only orch's own commands, at `auto` every tool inside
this folder (no other folders, no websites), at `full` everything. Pick it here: `orch config set workspace.agent copilot`.
orch refuses to start an agent when its home folder (`ORCH_HOME`, `~/.orch-tool`) is inside the start folder or under
the temp folder: the agent could then change orch's own settings.

Live sessions close by themselves after an hour of waiting (or an hour after the ticket is Done); Continue picks the
conversation up again. Change the hour: `orch config set workspace.live_idle_minutes 120`.
A simulator or an Xcode build takes most of a computer for minutes. To keep them off this computer:
`orch config set workspace.ios_builds ci` (back: `here`). Every helper is then told at its start that builds and
tests of the iOS app run in CI only, and orch refuses a helper's command that starts an iOS Simulator or an Xcode
build (`xcodebuild`, `xcrun simctl boot`, the Simulator app) with the name of the CI workflow to use instead. Only
a person changes the setting. It reads the command as text: a script that runs `xcodebuild` is not seen.
The helper sandbox (being built, ORCH-4110) limits what a helper's files and network reach:
`orch config set sandbox.mode on` (`off` is the default; `required` refuses a start this computer cannot limit),
`sandbox.network off|list|open` and `sandbox.hosts a.example,b.example` for `list`. It is kept in the orch home,
not in the workspace. A ticket can only narrow it: `orch config set sandbox.network off --ticket <id>`
(`workspace` follows the workspace again, a person's choice). Helpers may only make it stricter. Every run start
says what it limits; until the engine for a system is built it says "Not limited yet", and
`python -m orch.sandboxescape` shows which ways out are still open on this computer.
Any number of helpers may work at once. To allow fewer, pick a number in Settings > Helper > Helpers at
once (or `orch config set workspace.live_max 3`; `none` is no limit again): the next start waits in line
until one is finished.
Of the helpers orch starts by itself (a repeat, a wait that is over, a problem report) at most 2 work at once, and
none starts while the computer is busy; the next waits in line. Your own starts never wait for this. Change the
number: `orch config set workspace.auto_max 4` (1 to 10). `orch doctor` shows it and how many work now.

## Start, watch and stop work

```sh
$ orch ticket new "Fix the invoice export"
$ orch check add <id> "Export the file"
$ orch run start <id>
$ orch run status <id>
$ orch run attach <id>  # skip
$ orch run interrupt <id>
$ orch run stop <id>
```

- `run start` starts the chosen agent on the ticket. Only one agent works on a ticket at a time. If one is busy, your text is
  queued and goes in when it is ready. `--agent <name>` uses another agent for this run.
- `run attach` shows the agent's live screen (a tmux session; on Windows orch's own terminal). `--watch` only watches. Detach with Ctrl+B then D; the agent keeps working.
- `run interrupt` stops only the current step (like pressing Esc in the agent); the session stays and waits for your next message.
- `run stop` ends the session. The work done so far stays on the ticket, and the conversation stays in the ticket's History.
- Sessions without a ticket (empty helper, chat helper, plain terminal, Manager) have the same two: `orch session stop <kind>` and `orch session end <kind>`.
- Add-ons (automation, Focus, the phone) start work through the same `orch run start`, so there is never a second agent on a ticket.
- `run continue <id> "<text>" --id <message id>` sends a stopped helper a message and starts it on its saved
  conversation in one step (the dashboard's Send in a stopped helper's chat). The same message id never sends twice. With
  no saved conversation on this computer it refuses and starts nothing; start fresh instead.
- In a stopped helper's chat, a message that starts with `!` runs on this computer (`orch run local`, only from the
  signed-in dashboard): one line, in the workspace folder, at most 10 minutes, with Stop. Its output shows in the chat and
  the helper is told on its next start. `orch run jobs <id>` lists them.

## Sessions: Continue or Start fresh

orch remembers the agent's conversation for each ticket. The next start **continues** it. To begin again from the ticket
(tasks, proof, summary) without the old conversation:

```sh
$ orch run start <id> --fresh
```

If the conversation cannot be continued (another agent, another computer, session gone), orch starts fresh and says so.

## tmux: needed for a live session on a Mac and on Linux

A live session runs in [tmux](https://github.com/tmux/tmux). The install line gets it for you on a Mac and on Linux:
with Homebrew, apt or dnf when one of them is there, else it stops with one line that says how to get it.

With Focus on (the live page of every helper), a start that would open a live session is refused while tmux is
missing, with the line that installs it (`brew install tmux` on a Mac); `orch doctor` says the same. A helper then
never works out of sight because one program is missing. A computer installed before the installer got tmux gets it
when Focus is turned on and after every update (`orch focus setup`, the same package managers as the installer, never
asking a password).

Without Focus, and for agents that cannot run live, `run start` runs the task once and stops when the agent exits:
you see its steps in its output file (`.orch/run/logs/<id>-<run>.log`), and `orch run attach` says so instead of
opening a screen.

Windows needs nothing extra: it has no tmux, so orch runs the live session in its own terminal there (built on the
Windows pseudo console, in Windows 10 from version 1809 and Windows 11). It works like the tmux one: Focus shows the
live terminal, it fits the pane, a page can leave and come back without ending the helper, and `orch run attach`
opens it in your own terminal. Only a Windows older than that still works one step at a time.

## A live agent that waits before it starts

Some tools ask a question the first time they open a folder (Claude asks whether to trust it). orch answers the trust
question in the tool's own settings before a live start. If the tool still shows a screen that waits for a person, the run
shows that question, not "working": open the live session with `orch run attach <id>` and answer it.

Every agent run may use the `orch` command itself, so it can add tasks, tick them and write the summary.
