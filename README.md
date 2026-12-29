<p align="center"><img src="docs/images/orch-banner.png" alt="orch: your agents do the work, you keep every decision" width="100%"></p>

<p align="center">
  <b>A shared to-do list for your AI agents, with proof (called Evidence in orch) for every task and one-tap answers from you.</b><br>
  Works with Claude Code, Codex, GitHub Copilot or any command. Runs on your own computer. Open source, and a working prototype.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache%202.0-2fc6a3?style=flat-square"></a>
  <img alt="macOS, Linux, Windows" src="https://img.shields.io/badge/runs%20on-macOS%20%C2%B7%20Linux%20%C2%B7%20Windows-30343c?style=flat-square">
  <img alt="Python 3.12, Rust, Swift" src="https://img.shields.io/badge/built%20with-Python%20%C2%B7%20Rust%20%C2%B7%20Swift-30343c?style=flat-square">
  <img alt="Status: prototype" src="https://img.shields.io/badge/status-prototype-ff6b5a?style=flat-square">
</p>

<p align="center">
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-who-is-it-for">Who it is for</a> ·
  <a href="#-what-you-get">Features</a> ·
  <a href="#-why-not-another-tool">Compare</a> ·
  <a href="SECURITY.md">Security</a> ·
  <a href="#-see-it">Screens</a> ·
  <a href="#-how-it-fits-together">How it works</a> ·
  <a href="#-add-ons">Add-ons</a> ·
  <a href="#-guides">Guides</a>
</p>

<br>

<p align="center"><img src="docs/images/readme/orch-demo.gif" alt="The orch dashboard Home: Anna answers 'Which photo goes on top?' with one click and closes a finished result; the helper starts working on the newsletter by itself" width="900"></p>

## Why orch

AI agents can do real work now. The hard part is everything around it: **what are they doing, is it really done, and
how do they reach you when they need a decision?** Most of the time the answer is a chat window you have to watch.

orch gives every piece of work a **ticket**. Your agent splits it into **tasks**, and a task only counts as done with
**evidence**: a pull request, a file, a test run, a link. When the agent needs you, it asks a **question** with options and
a suggested answer, and you tap one in the dashboard or on your phone. Everything else it just does.

<p align="center"><img src="docs/images/readme/orch-flow.svg" alt="Five steps: you write a ticket, your agent works and adds evidence to each task, it asks you, you answer in one tap, you check the result" width="900"></p>

> **The idea:** the agent works on its own. You decide only what matters: a production deploy, money, words that go
> public. Never "may I do this?". One tool for marketing, sales, support and development, on
> your own laptop, with your own skills, secrets and agent.

## 👥 Who is it for

Three kinds of people, each with a real case from our own demo:

| Who | Before | With orch |
| --- | --- | --- |
| **People who bill their time**<br>consultants, freelancers | An hour every Friday piecing together where the hours went, and paid work still forgotten. | Every Friday a ticket opens by itself. The helper reads the calendar, notes and tickets, writes one line per piece of work with its evidence, and asks "Send these 23 entries (38.5 h)?" before anything goes to billing. **About 10 minutes of checking.** |
| **People who share results with customers**<br>project leads, sales, marketing | A presentation by tomorrow, mailed around as attachments or put in some public cloud. | One ticket: "Build the presentation and give me a private link." The helper builds the slides and shows them; only after your yes does it make a private, encrypted link that stops working after a set time. **A shareable result the same day.** |
| **Teams that need a small tool**<br>team leads, office | A small app (the team trip: who comes, which train, the hotel) is a project for IT, so it ends in a spreadsheet. | One ticket describes what the team needs. The helper builds a small app with its own data and puts it in the team's private network, on computer and phone. **A working tool in an afternoon.** |

The same for all three: one ticket per piece of work, evidence on every step, and a question before anything leaves
your hands. Times are from our own demo.

## ✨ What you get

<table>
<tr>
<td width="33%" valign="top">

**🗂️ Tickets with evidence**<br>
Plain files in your project (`.orch/`). Tasks only count with evidence. Every change lands in the history, with who did it.

</td>
<td width="33%" valign="top">

**💬 One-tap questions**<br>
Options and a suggested answer, on the dashboard and your phone. The agent keeps working on everything else.

</td>
<td width="33%" valign="top">

**🖥️ Dashboard**<br>
One page on your own computer: what needs you, what your helpers do right now, what is ready to review.

</td>
</tr>
<tr>
<td valign="top">

**🔴 Live**<br>
Watch every helper session as it works, answer it, or send it a message.

</td>
<td valign="top">

**⏰ Automation**<br>
Start work at a time, on a repeat (every Monday 08:00), or when a message, a webhook or your phone sends it.

</td>
<td valign="top">

**🏭 Factory**<br>
Describe an idea. Your helper plans the whole run; you press Start.

</td>
</tr>
<tr>
<td valign="top">

**📱 iPhone app**<br>
Chats with your workspaces: answer, talk instead of type, get the finished work with a link.

</td>
<td valign="top">

**🔗 Relay**<br>
Workspaces, phones, partner companies and webhooks talk to each other, under rules your admin sets.

</td>
<td valign="top">

**🔒 Publish**<br>
Share a file end-to-end encrypted, or put a small app online, by private link.

</td>
</tr>
<tr>
<td valign="top">

**🔀 Merge queue**<br>
Pull requests wait for their checks, are tested together on top of develop, and merge when green.

</td>
<td valign="top">

**🧠 Lessons, Skills, Usage**<br>
Helpers remember what they learned, you see what they may use, and how much of each subscription is spent.

</td>
<td valign="top">

**🧩 Your own add-ons**<br>
A small Python package with a manifest: a command, a skill, a dashboard page. [How →](#build-your-own-add-on)

</td>
</tr>
</table>

## 🤔 Why not another tool?

Maybe another one fits you better. These are the ones people ask about, checked in their own documentation on
22 December 2026. Several work well next to orch.

| Tool | Choose it when | What orch does differently |
|---|---|---|
| **[Claude Code](https://code.claude.com/docs/en/interactive-mode)** alone<br>its task list, hooks and phone app | One agent tool is enough and you like to follow the conversation. Nothing extra to install (on the newest models you switch the task list on yourself). A [hook](https://code.claude.com/docs/en/hooks) you write can stop a task from being marked done, and [Remote Control](https://code.claude.com/docs/en/remote-control) brings the session to iPhone and Android. | The ticket outlives the session and the tool: evidence, questions and history stay in your project, for any agent. The evidence rule is there without writing a hook. |
| **[GitHub Issues with agents](https://docs.github.com/en/copilot/concepts/agents/about-third-party-coding-agents)**<br>Copilot, Claude, Codex | Your work is code on GitHub and your team already lives there. Agents can run in the cloud with your laptop closed, and the result is a pull request to review. | Works without GitHub or git, on your own computer, also for work that is not code. |
| **[Backlog.md](https://github.com/MrLesk/Backlog.md)** | You want the closest thing to orch, but smaller and more mature: Markdown tasks in git, a board in the terminal and browser, and an inbox for the agent's questions. A task with unchecked criteria cannot be closed without `--force`. | A ticked box is not enough: each task needs its evidence attached. orch also starts and watches the agents, and asks you on your phone. |
| **[Vibe Kanban](https://github.com/BloopAI/vibe-kanban)** | You want a board where each agent has its own branch, with comments on the diff and a preview of your app, for ten or more agent tools. Its company [closed in April 2026](https://vibekanban.com/shutdown); the community carries it on. | Built around evidence and decisions, not around reviewing diffs. No diff comments or app preview like theirs. |
| **[claude-squad](https://github.com/smtg-ai/claude-squad)** | You live in the terminal and want several agents side by side, each in its own git copy. Small and quick to learn. | Keeps what was decided and shown by evidence after the session ends, and has a dashboard for people who do not use a terminal. |
| **[Conductor](https://www.conductor.build/docs)** | You write code on a Mac and want the most polished app for parallel agents: diffs, checks, merging, cloud workspaces and an iPhone app. The Mac app is free today, but not open source. | Open source, also on Windows and Linux, and not only for code. |

**Where orch is weaker today:** it is a young prototype with a small community, it has more parts to learn than most of
these, there is no hosted version, and the phone app is iPhone only. If you only want several coding agents in
parallel, claude-squad or Conductor gets you there faster.

Something wrong or out of date here? [Tell us](https://github.com/severinlindenmann/orch/issues/new).

## 🔐 What leaves your machine

**orch itself sends your tickets nowhere:** no account, no telemetry. Your agent still talks to its own provider, as it
does without orch. Relay and publish are optional and run on your own server: the relay's admin can read messages;
published files are end-to-end encrypted.

**[Read exactly what leaves, what your agent may do without asking, and what orch does not protect →](SECURITY.md)**

## 🚀 Quick start

```sh
curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/main/install.sh | sh   # macOS and Linux
# open a new terminal, so it finds orch
cd my-project
orch init --recommended      # tickets, plus five add-ons such as the dashboard (shows what it adds, asks first)
orch start                   # opens the dashboard in your browser
```

orch works with an agent tool you already have (Claude Code, Codex, Copilot or any command): see
[Pick an agent](docs/agents.md#pick-an-agent).

Windows (PowerShell): `irm https://raw.githubusercontent.com/severinlindenmann/orch/main/install.ps1 | iex`.
No admin rights and no git needed, with one exception: orch uses tmux on macOS and Linux. The installer gets it with
Homebrew on a Mac (without Homebrew, [install that first](https://brew.sh)) or with apt or dnf on Linux, which asks
for your admin password.
orch is a plain Python tool: it never installs or needs an `.exe` or a Mac app.
Then just tell your agent what you want: it makes the ticket itself.

**New here?** [orch in 5 minutes with Claude Code](docs/setup-guide.md) shows every step with a picture.

Or see a first ticket with proof by hand, in a minute (`MP-1` is the name `orch ticket new` prints):

```sh
orch ticket new "Write a welcome note"
orch check add MP-1 "Write the note"
echo "Welcome!" > note.md
orch check done MP-1 c1 --file note.md      # done only counts with proof: here the file
orch ticket show MP-1
```

<p align="center"><img src="docs/images/readme/orch-terminal.svg" alt="A terminal: orch init, a new ticket, a task, a question for a person, and orch needs listing what waits for you" width="760"></p>

<details>
<summary><b>More about installing</b> (the develop version, Windows details, a Linux server)</summary>

<br>

The lines above install the released version from `main`. GitHub opens this repository on `develop`, where the next
version is built. To try it, set `ORCH_REF` (a branch, tag or commit):

```sh
curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/develop/install.sh | ORCH_REF=develop sh
```

```powershell
$env:ORCH_REF = "develop"; irm https://raw.githubusercontent.com/severinlindenmann/orch/develop/install.ps1 | iex
```

The installer brings [uv](https://docs.astral.sh/uv/) if it is missing, then the `orch` command. On a Mac and on Linux
it also installs tmux when it is missing (a helper's live terminal runs in it). On Windows, if a company rule blocks
`orch.exe`, the installer finds that itself and makes plain `orch` start the same orch through its own Python.
The **orch Companion** Mac menu bar app (it records calls for Meetings) is an optional extra from the releases page.
`orch update` keeps orch and its add-ons up to date; `orch doctor` says what is wrong here.

**Keep it running on a Linux server.** On a laptop, `orch start` runs the add-ons as background programs. On a
server nobody signs in after a restart, so let orch install itself as a service of your account (systemd). In your
workspace folder:

```sh
orch start --install-service
```

It starts the add-ons now and again after every restart, with the PATH your helpers need (also for tools installed
with npm into your home folder). Run it once per workspace, and again after you move the folder or install a helper
tool somewhere new. If your account may not start services at boot, orch prints the one line an admin runs once
(`sudo loginctl enable-linger <you>`). Take it out again with `orch stop --remove-service`.

The whole way for a new workspace on a remote Linux machine, with the relay and sign-in: [docs/remote-linux.md](docs/remote-linux.md).

</details>

## 📸 See it

<table>
<tr>
<td width="50%" valign="top"><b>A ticket asks you</b><br><sub>Options, a suggested answer, the tasks done so far.</sub><br><img src="docs/images/readme/dashboard-ticket-question.png" alt="A ticket waiting for an answer: Which photo goes on top? with two options, the first suggested"></td>
<td width="50%" valign="top"><b>A result to check, with its evidence</b><br><sub>Every task carries what came out and the evidence.</sub><br><img src="docs/images/readme/dashboard-ticket-review.png" alt="A finished ticket with three tasks done, each with a one-line summary and evidence"></td>
</tr>
<tr>
<td valign="top"><b>Review</b><br><sub>Everything that needs you, one after the other.</sub><br><img src="docs/images/readme/dashboard-review.png" alt="The Review page with three items waiting and one-tap answers"></td>
<td valign="top"><b>Live</b><br><sub>Every helper at work, and who needs you.</sub><br><img src="docs/images/readme/dashboard-focus.png" alt="The Live page with three helper cards: a review, a question and one working"></td>
</tr>
</table>

<details>
<summary><b>More screens</b> (tickets, automation)</summary>
<br>
<table>
<tr>
<td width="50%" valign="top"><b>Tickets</b><br><sub>List, board or calendar, grouped by what needs you.</sub><br><img src="docs/images/readme/dashboard-tickets.png" alt="The ticket list grouped into Needs you, Review, Working and Backlog"></td>
<td width="50%" valign="top"><b>Automation</b><br><sub>Repeats in plain words, and the week ahead.</sub><br><img src="docs/images/readme/dashboard-schedule.png" alt="The Automation page: the coming week and three repeating tickets"></td>
</tr>
</table>
</details>

**On your phone.** The dashboard works at phone width, and the iPhone app turns your workspaces into chats: questions
with buttons, voice notes, finished work with a link.

<p align="center"><img src="docs/images/readme/dashboard-phone.png" alt="The dashboard at phone width: Home, a ticket with a question, the ticket list and Review" width="900"></p>
<p align="center"><img src="docs/images/readme/phone-app.png" alt="The iPhone app: workspaces as chats, questions with a suggested answer, finished work with Looks good, talking instead of typing, and lock screen notifications" width="900"></p>

**Relay and publish, on your own server.**

<table>
<tr>
<td width="50%" valign="top"><b>Relay: the overview</b><br><sub>Your workspaces, phones, and the messages between them.</sub><br><img src="docs/images/readme/relay-admin.png" alt="The relay admin overview: six workspaces online, messages waiting, the busiest connections and recent activity"></td>
<td width="50%" valign="top"><b>Relay: who can do what</b><br><sub>One switch per connection: messages, tasks, start work.</sub><br><img src="docs/images/readme/relay-rules.png" alt="The relay page Who can do what: six connections between workspaces, each with switches for messages and files, tasks and starting work"></td>
</tr>
<tr>
<td valign="top"><b>Publish: shared files</b><br><sub>Names and contents are encrypted; not even the admin can read them.</sub><br><img src="docs/images/readme/publish-admin.png" alt="The publish admin Files page: six encrypted files grouped by workspace, each with the days left"></td>
<td valign="top"><b>What people see behind a link</b><br><sub>The file opens in the browser, with Download and Copy link.</sub><br><img src="docs/images/readme/publish-file-page.png" alt="The public page of a shared file: a help-centre FAQ shown in the browser with Download and Copy link"></td>
</tr>
</table>

## 🧭 How it fits together

<p align="center"><img src="docs/images/orch-architecture.png" alt="Architecture: agents, the orch command, tickets and the dashboard stay on your computer; it connects outward only to relay and publish on your own server; phones, other workspaces, partner companies, webhooks and browsers reach the server; admin pages are private-network only" width="100%"></p>

- **Your computer does the work.** Agents, tickets and the dashboard stay on your laptop, office PC or Linux server.
  Tickets are plain files: they work with no git, local git or a remote.
- **Your server connects.** Relay and publish run on a server you own. Your workspace only ever connects
  **outward**; nothing connects in to your laptop.
- **Everything is optional except the tickets.** Each add-on is off until you turn it on, and orch shows no trace of it until then.

<details>
<summary><b>The same as a diagram GitHub draws</b></summary>

```mermaid
flowchart LR
  subgraph PC["Your computer"]
    AG["Your agent<br/>Claude Code, Codex, Copilot, any command"] -->|"reads the skill,<br/>runs orch"| CLI["orch command"]
    CLI --> T[(".orch/ tickets<br/>plain files")]
    T --> DASH["Dashboard + add-ons"]
    DASH -->|"your clicks run<br/>the same commands"| CLI
  end
  subgraph SRV["Your server"]
    REL["Relay<br/>messages, rules, webhooks"]
    PUB["Publish<br/>encrypted files, small apps"]
  end
  CLI -- "HTTPS, outward only" --> REL
  CLI -- "HTTPS, outward only" --> PUB
  PHONE["iPhone app"] --> REL
  OTHER["Other workspaces<br/>and partner companies"] --> REL
  HOOK["Webhooks<br/>GitHub, forms, payments"] --> REL
  BR["Anyone with a link"] --> PUB
```

</details>

<p align="center"><img src="docs/images/orch-relay-publish.png" alt="Relay carries messages between workspaces, phones, webhooks and partner companies under rules the admin sets; publish shares end-to-end encrypted files and small apps by link" width="100%"></p>

## 🧩 Add-ons

Turn one on with `orch addon add <name>`, off with `orch addon remove <name>`. `orch addon list` shows them all.

| | Add-on | What it does |
|---|---|---|
| 🖥️ | **dashboard** | One page with every ticket and what needs you |
| 🔴 | **focus** (Live) | The live page of every helper session: watch it work, answer, send a message |
| ⏰ | **automation** | Starts your agent at a time, on a repeat, or when the phone or another workspace sends work |
| 🏭 | **factory** | Turn an idea into finished work: your helper proposes the run, you press Start |
| 🔀 | **pull-requests** | Pull requests with their checks on each ticket; merge when green and the merge queue |
| 📁 | **files** | Browse and search every file in the workspace |
| 🧠 | **lessons** | Helpers remember what they learned here |
| 📥 | **context** | Mails, notes and pasted text kept here, linked to tickets; you decide where each one goes (preview) |
| 📈 | **monitor** | Watches this computer's processor, memory and disks and the programs helpers start ([guide](docs/monitor.md)) |
| 💳 | **usage** | The accounts your helpers spend on, their limits and order, and what the helpers did |
| 🛠️ | **skills** | Everything your helpers get here, what is turned off, and a health check |
| ⚙️ | **services** | Keep background jobs running (a web preview, a watcher) |
| 🌐 | **browse** | Helpers read public web pages in a private browser |
| 🗒️ | **personal** | Your notes, meetings, calendar and mail, shared with helpers only by your rules (preview) |
| 🏢 | **network-reach** | Single commands on a computer in a customer's network, with their written ok (preview) |
| 🔄 | **sync** | Keeps a copy of tickets and files on this or another computer; never secrets |
| 🔒 | **publish** (built in) | Share a file or a small app by private link |
| 🔗 | **relay** (built in) | Messages and work between workspaces, phones and webhooks |

`orch init --recommended` turns on five: dashboard, focus (Live), automation, lessons and monitor. Details: [docs/addons.md](docs/addons.md).

## 📚 Guides

### Set up a workspace

1. **Install** (see [Quick start](#-quick-start)) and run `orch init` in your project folder. It finds your agent tool
   (Claude Code, Codex or Copilot; any other command works too) and teaches it the tickets through a skill.
2. **Turn on the dashboard**: `orch init --recommended`, then `orch start`. It opens in your browser.
3. **Work**: tell your agent what you want, or make a ticket yourself:
   ```sh
   orch ticket new "Fix the invoice export"
   orch run start <id>          # start your agent on it
   orch needs                   # what waits for you
   ```
4. **Optional, relay and phone**: your admin clicks **Add workspace** on the relay admin page and gives you a short
   text: paste it to your agent. For your iPhone, the admin adds you under **People**, then clicks **New phone code**
   (**Phones and browsers**) and picks you; scan the code with the orch app.
   Are you your own admin? Set up your relay server first: [docs/relay.md, Deploy](docs/relay.md#deploy).

<details>
<summary><b>Common commands</b></summary>

<br>

Almost every command takes `--json` for agents (a few, such as `orch dashboard serve`, do not), and prints the next step.

| Command | What it does |
|---|---|
| `orch ticket new "Title"` / `list` / `show <id>` | Make and look at tickets |
| `orch check add <id> "Task"` / `orch check done <id> <task> --note ...` | Tasks, with evidence |
| `orch ask <id> "Question?" --option A --option B --recommend A [--phone]` | Ask a person; `--phone` also sends it to the phone |
| `orch wait <id> --until <time>` | Pause a ticket until a time or an answer |
| `orch run start <id>` / `attach` / `stop` | Start your agent on a ticket, watch it, stop it |
| `orch needs` | Everything that waits for you |
| `orch publish file <path>` / `orch publish app <folder>` | Share an encrypted file or put a small app online |
| `orch relay inbox` / `send <workspace> "text"` | Read messages, message another workspace |
| `orch addon add\|list\|remove` / `orch update` | Add-ons and updates |
| `orch start` / `stop` / `status` | The background add-ons (dashboard, automation, ...) |
| `orch pause` / `resume` | Stop all automation in this workspace, and turn it back on |
| `orch doctor` / `orch report` | See what is wrong with orch here; report a problem |

More: [tickets](docs/workspace.md) · [agents](docs/agents.md) · [add-ons](docs/addons.md) · [factory](docs/factory.md) ·
[dashboard](docs/dashboard.md) · [publish](docs/publish.md) · [relay](docs/relay.md) · [phone](docs/mobile.md) ·
[words used](docs/wording.md)

More guides: [chat](docs/chat.md) · [spaces](docs/spaces.md) · [secrets](docs/secrets.md) ·
[people and rights](docs/people.md) · [jobs](docs/jobs.md) · [webhooks](docs/relay.md#webhooks) ·
[relay groups](docs/relay.md#relay-groups) · [context](docs/addons.md#context) · [monitor](docs/monitor.md) ·
[other commands](docs/commands.md)

</details>

### Build your own add-on

An add-on is a small Python package with a manifest: it brings a command, a skill for your agent and, if you like, a
dashboard page. Try yours with `orch addon add ./my-addon`. Start with the simplest kind, one Python file:
[write your own add-on](docs/write-an-addon.md).

<details>
<summary><b>Show the add-on guide</b></summary>

<br>

The core knows no add-on by name: everything goes through one contract
([`contracts/addon-manifest.md`](contracts/addon-manifest.md)), and add-ons talk to orch only through the `orch`
command with `--json`, never by importing it.

```
my-addon/
  pyproject.toml                   # [project.entry-points."orch.addons"] my-addon = "orch_my_addon"
  src/orch_my_addon/
    __init__.py
    __main__.py                    # parses argv: orch my-addon <command> [--json]
    orch-addon.toml                # the manifest: name, command, skill, dashboard page
    skills/orch-my-addon/SKILL.md  # teaches the agent your command, in plain words
```

```toml
# orch-addon.toml
schema = "orch.addon/1"
orch_api = 1
name = "my-addon"
version = "0.1.0"
description = "Says hello. A command, a skill and a dashboard page."
run = "orch_my_addon"
skill = "skills/orch-my-addon"

[dashboard]          # optional: a page in the dashboard
label = "Hello"
icon = "star"
```

```sh
orch addon add ./my-addon      # try it in this workspace (marked "local, not checked by orch")
orch my-addon --help
```

```mermaid
flowchart LR
  M["orch-addon.toml"] --> CORE["orch core"]
  CORE -->|"orch my-addon …"| CMD["your command"]
  CORE -->|"copies on turn-on"| SK["your skill<br/>+ AGENTS.md line"]
  CMD -->|"orch ticket list --json<br/>orch ext set …"| CORE
  DASH["Dashboard"] -->|"orch my-addon view --json"| CMD
  CMD -->|"blocks: stat, list, table,<br/>calendar, chart …"| DASH
```

- **Your data:** `.orch/addons/<name>/`, the ticket key `ext.<name>`, and the `[<name>]` table in `.orch/config.toml`.
- **A dashboard page:** `orch <name> view --json` returns blocks from [`contracts/addon-view.schema.json`](contracts/addon-view.schema.json)
  (stat, list, calendar, table, chart, …). No HTML or JS from an add-on reaches the page; buttons run `orch <name> act <verb>`.
- **Background work:** `background = true` and `start` / `stop` / `status` commands; `orch start` runs them.
- **The smallest working example:** [`e2e/fixtures/hello-world`](e2e/fixtures/hello-world). Full reference:
  [docs/workspace-addons.md](docs/workspace-addons.md).

</details>

### Develop orch

orch is one repository with a folder per part: Python for the command and add-ons, Rust for the servers, Swift for
the phone. Branch from `develop`, test in isolation, open the pull request against `develop`.
**New here? Start with [CONTRIBUTING.md](CONTRIBUTING.md)**: first issues, build and test, and work written with AI.

<details>
<summary><b>Show the develop guide</b></summary>

<br>

Every pull request runs only the checks of the folders it touches.

| Folder | What | Stack | Test it |
|---|---|---|---|
| [`workspace/`](workspace) | The `orch` command and its skills | Python, uv | `cd workspace && uv run pytest -q -n 2 tests/<file>` |
| [`workspace-addons/`](workspace-addons) | The add-ons (dashboard, Live, automation, ...) | Python, plain HTML/CSS/JS | `uv run pytest` in the add-on's folder; dashboard click-throughs: `node workspace-addons/dashboard/clickthrough/run.cjs --only <name>` |
| [`relay/`](relay) | Messages, rules, webhooks, phone API | Rust | `cargo test` (on a shared computer: [docs/relay.md](docs/relay.md#tests)) |
| [`publish/`](publish) | Encrypted files and small apps | Rust | `cargo test` (on a shared computer: [docs/publish.md](docs/publish.md#tests)) |
| [`mobile/`](mobile) | iPhone app | Swift | in CI |
| [`contracts/`](contracts) | Shared formats with test vectors | JSON Schema | `uv run --with jsonschema --with rfc3339-validator --with cryptography python contracts/validate.py` |
| [`e2e/`](e2e) | End-to-end scenarios | Playwright, scripts | `e2e/run.sh A` |
| [`brand/`](brand) | Logo, colours, design tokens | | |

1. **Fork or branch from `develop`**, and open the pull request against `develop` (`main` is the released version).
2. **Test in isolation.** Never against your real orch: give every test run its own home folder below your home,
   for example `T=$(mktemp -d ~/.orch-test/run.XXXX)`, then
   `env -i PATH=$PATH HOME=$T ORCH_HOME=$T/orch ORCH_HOME_STRICT=1 uv run pytest -q tests/<file>`.
3. **Read the rules first:** [`AGENTS.md`](AGENTS.md) (R0–R9: plain words, one design system, opt-in add-ons,
   security for relay and publish). The design system lives in `workspace/src/orch_ui/static`; specs are in
   [`docs/`](docs) (start with [`docs/overview.md`](docs/overview.md)).
4. orch is built with orch: every change is an orch ticket, every pull request goes through the merge queue.

</details>

## 🛡️ Security in plain words

- **Files are end-to-end encrypted.** The key is part of the link (after the `#`), so the server never receives it. Not even the admin can read a file.
- **Relay messages are encrypted on disk**, and the relay admin can read them. Treat the relay as a server you trust.
- **Admin pages are never public.** They open only from the admin's own devices on the private network, with an admin token.
- **Secrets never go into tickets or git.** They live in `.orch/secrets/`, ignored by git, and orch scans text before it leaves.
- **You choose what helpers get.** Shared skills, tools and credentials reach a workspace only when the admin provides them.

## 🔭 Where it is going

orch is a **prototype**: it runs every day and is tested, but expect rough edges. The goal is a product anyone installs
on their own laptop, Windows or Mac, that keeps their own skills, secrets, tools and agent, and works the same for
marketing, sales, support or development. Workspaces hand each other work over the relay, across teams and companies,
while every decision that matters stays with a person. Progress: [`docs/CHECKLIST.md`](docs/CHECKLIST.md).

**Want to try it and tell us how it went?** [The guide for first testers](docs/try-orch.md) takes about half an hour.

## License

[Apache License 2.0](LICENSE). Copyright notice in [NOTICE](NOTICE).
