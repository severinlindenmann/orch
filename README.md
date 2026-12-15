<p align="center"><img src="brand/logo.svg" width="72" alt="orch logo"></p>

<h1 align="center">orch</h1>

<p align="center"><b>Give your AI agents a shared to-do list that shows its proof, and an easy way to reach you and each other.</b></p>

<p align="center"><img src="docs/images/orch-banner.png" alt="orch: your agents do the work, you keep every decision. The dashboard Home shows what needs you: a result to check and two questions with one-click answers" width="900"></p>

orch works with the agent tool you already use: Claude, Codex, GitHub Copilot, or any command you can type. Your agent keeps its work in
simple **tickets**. Every task needs **proof** before it counts as done. When the agent needs a decision, it
asks you a **question**, and you can answer from your browser or your iPhone.

<p align="center"><img src="docs/images/orch-questions.png" alt="When an agent needs you, it asks: the same question on the dashboard Home and on a phone, with a suggested answer" width="900"></p>

> Status: **prototype**. It runs and is tested, but expect rough edges.

## What you get

Five parts. Use one or all of them. The first part works fully on its own, with no server.

| | Part | What it does |
|---|---|---|
| 1 | **Workspace: the `orch` command and skills** | Tickets, checklists with evidence, questions and history, stored as plain files in your project (`.orch/`). Your agent learns how to use them from a skill. |
| 2 | **Add-ons** (each one off until you turn it on) | **Dashboard**: a page on your own computer with all tickets and what needs you. **Focus**: the live page of every helper session. **Automation**: starts your agent at the right time, or when a message arrives. **Factory**: turn an idea into finished work, you press Start. **Pull requests**: the merge queue and merge when green. Also Files, Lessons, Insights, Usage, Skills, Services, Browse, Personal and Sync: see [docs/addons.md](docs/addons.md). |
| 3 | **Publish** (works alone) | Share a file with a link. The file is encrypted, and only people with the full link can open it. Also hosts small apps. |
| 4 | **Relay** (works alone) | Lets your workspaces, your phone and outside services (webhooks) talk to each other, and share skills and tools. |
| 5 | **iPhone app** | Answer your agents' questions with one tap, and send them text or voice notes. |

<table>
<tr>
<td width="50%" valign="top"><b>Dashboard: one ticket</b><br><img src="docs/images/dashboard-ticket.png" alt="A ticket in the dashboard with its question, tasks done and what was asked"></td>
<td width="50%" valign="top"><b>Publish: encrypted files</b><br><img src="docs/images/publish-files.png" alt="Publish admin page listing encrypted file shares"></td>
</tr>
<tr>
<td width="50%" valign="top"><b>Relay: workspaces and phones</b><br><img src="docs/images/relay-overview.png" alt="Relay admin overview with workspaces and phones"></td>
<td width="50%" valign="top"><b>What people see when you share a file</b><br><img src="docs/images/file-download-page.png" alt="The page behind an encrypted file link, with a Download button"><br><br><b>iPhone: answer a question</b><br><img src="docs/images/iphone-questions.png" alt="iPhone app showing two questions with recommended answers" width="260"></td>
</tr>
</table>

## How it fits together

<p align="center"><img src="docs/images/orch-architecture.png" alt="Architecture: agents, the orch command, tickets and the dashboard stay on your computer; it connects outward only to relay and publish on your own server; phones, other workspaces, partner companies, webhooks and browsers reach the server; admin pages are private-network only" width="1000"></p>

The same picture as a diagram GitHub draws itself:

```mermaid
flowchart LR
  subgraph PC["Laptop / customer PC"]
    AG["Agent: Claude, Codex, Copilot, any command"] --> CLI["orch CLI + skills"]
    CLI --> FILES[".orch/ tickets (plain files)"]
    FILES --> DASH["Dashboard (localhost)"]
    FILES --> SCHED["Automation"]
  end
  subgraph VPS["Your VPS"]
    PUB["publish.severin.io<br/>/f/ encrypted files, /a/ apps, workspace API"]
    REL["relay.severin.io<br/>inbox, rules, webhooks, shared tools, phone API"]
  end
  CLI -- "HTTPS, outward only" --> PUB
  CLI -- "HTTPS, outward only" --> REL
  BR["Browser with a link"] --> PUB
  OTHER["Other workspaces"] --> REL
  PHONE["iPhone app"] --> REL
  REL -. "voice to text" .-> DG["Deepgram"]
  REL -. "push" .-> APNS["Apple push"]
  ADMIN["Admin portals<br/>private network only"] -.-> PUB
  ADMIN -.-> REL
```

Your workspace only ever connects **outward**. Nothing connects in to your laptop.

<p align="center"><img src="docs/images/orch-relay-publish.png" alt="Relay and publish on your own server: relay carries messages between workspaces, phones, webhooks and partner companies under rules the admin sets; publish shares end-to-end encrypted files and small apps by link" width="1000"></p>

<p align="center"><img src="docs/images/orch-governance.png" alt="Any model provider (Claude Code, Codex, GitHub Copilot, any command) works through the same tickets, proof and questions; governance through Skills, Usage, Insights, secrets kept out of tickets, self-hosted data and open source" width="1000"></p>

## Install

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/severinlindenmann/orch/main/install.ps1 | iex
```

This installs [uv](https://docs.astral.sh/uv/) if you do not have it, then the `orch` command. On a Mac and on Linux it also
installs tmux when it is missing (a helper's live terminal runs in it): with Homebrew, apt or dnf, else it stops and
says in one line how to get it (on Linux, installing tmux may ask for your password once). If it asks you to add a
line to your shell file, do that and open a new terminal. On Windows, if typing `orch` would start another copy or none, it
prints the first steps with the full path of the orch it installed instead. If a company rule blocks `orch.exe`, the
installer finds that itself and makes plain `orch` start the same orch through its own Python (an `orch.cmd` in your
own user folder). No admin rights and no git are needed (Windows too).

These lines install the released version, from the `main` branch: use them for a new setup. GitHub opens this
repository on `develop`, where the next version is built and not yet released. To try that one instead, set
`ORCH_REF` (a branch, tag or commit):

```sh
curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/develop/install.sh | ORCH_REF=develop sh
```

```powershell
$env:ORCH_REF = "develop"; irm https://raw.githubusercontent.com/severinlindenmann/orch/develop/install.ps1 | iex
```

orch is a plain Python tool (installed with uv). This is the complete, default install, and it works on machines
without admin rights or a network allow for new programs. It never installs or needs an `.exe` or a Mac app.
The **orch Companion** Mac menu bar app (it records calls for Meetings) is an optional extra that you download
yourself from the releases page. orch and every other feature work the same without it, and `orch doctor` never
reports a missing Companion as a problem.

### Keep it running on a Linux server

On a laptop, `orch start` runs the add-ons (dashboard and the others) as plain background programs, and you start
them again after you sign in. On a Linux server nobody signs in after a restart, so they stay off; `orch start`
says so there. To start them with the server, give them to your account's own service manager (no admin rights,
except for `enable-linger` on some servers):

```sh
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/orch.service <<'UNIT'
[Unit]
Description=orch add-ons of my workspace
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=%h/my-workspace
ExecStart=%h/.local/bin/orch start --no-open
ExecStop=%h/.local/bin/orch stop

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --now orch.service
loginctl enable-linger "$USER"     # your services start at boot, not at your first sign-in
```

Change `my-workspace` to your workspace folder (`%h` is your home folder) and the `orch` path to what
`command -v orch` prints. One unit per workspace: copy it as `orch-<name>.service`. After a restart, check with
`systemctl --user status orch.service` and `orch status`. If `loginctl enable-linger` is refused, ask the server's
admin to run `sudo loginctl enable-linger <your user>` once.

## First steps

In your project folder, run one of these:

```sh
orch init                  # local tickets: enough to start
orch init --recommended    # the same, plus the dashboard (optional; asks first)
```

1. `orch init` sets up the folder for your agent. When it says **orch is ready in this folder**, local tickets work:
   `orch ticket new "<title>"` makes the first one, or ask your agent to. If no agent was found, install yours and
   run `orch init` again.
2. Optional, the dashboard: `orch init --recommended` also turns on the dashboard, Focus and automation. It shows what
   it adds and asks first. Then `orch start` opens the **dashboard** in your browser: new tickets, what needs you,
   your agents at work, and (once connected) the Relay tab.
3. Optional, relay and phone: your admin clicks **Add workspace** on the relay admin page and gets a short text. Paste
   it to your agent, or run its two lines. For your iPhone, the admin clicks **Add phone**; open that invitation on the
   phone.
4. Later: `orch update` brings orch and the add-ons up to date.

### From the command line

Every step works as a command (handy for agents and scripts); the dashboard shows the same work:

```sh
$ orch ticket new "Fix the invoice export"
$ orch check add <id> "Export the file"
$ orch run start <id>
$ orch needs
```

Make a ticket, add tasks and start your agent on it; `orch needs` lists what waits for you. `orch init` asks which
agent tool to use (Claude, Codex or Copilot, whichever it finds; any other command works too). Add-ons one by one:
`orch addon list`, then `orch addon add <name>` ([docs/addons.md](docs/addons.md)).

Guides: [tickets](docs/workspace.md) · [agents](docs/agents.md) · [add-ons](docs/addons.md) · [factory](docs/factory.md) · [publish](docs/publish.md) · [dashboard](docs/dashboard.md) ·
[relay](docs/relay.md) · [phone](docs/mobile.md) · [words used](docs/wording.md)

## How tickets work

- A ticket is one small file in `.orch/tickets/`. Any agent tool can read and write it. It works with no git, local git or remote git.
- A ticket has **tasks**. A task only counts as done when it has **proof**: a pull request, a commit, a file, a link, a command or a note. Marking a ticket done is refused while a ticked task has none.
- Agents **ask questions** with options and a recommended answer. Questions show up in the dashboard and, if you want, on your phone. Once you answer, the agent carries on.
- Every change is written to the ticket's **history**, with who did it (`agent:codex`, `human:anna`) and when.
- A ticket can **wait** for a time or for an answer, and automation wakes the agent when that happens.

## Common commands

All commands accept `--json` for agents.

| Command | What it does |
|---|---|
| `orch ticket new "Title"` / `list` / `show <id>` | Create and look at tickets |
| `orch check add <id> "Task"` / `orch check done <id> <task> --note ...` | Tasks, with proof |
| `orch ask <id> "Question?" --option A --option B --recommend A [--phone]` | Ask a person; `--phone` also sends it to the phone |
| `orch wait <id> --until <time>` | Pause a ticket until a time or an answer |
| `orch run start <id>` / `attach` / `stop` | Start your agent on a ticket, watch it, stop it |
| `orch needs` | Everything that waits for you |
| `orch publish file <path>` / `orch publish app <folder>` | Share an encrypted file or deploy a small app |
| `orch relay inbox` / `send <workspace> "text"` | Read messages, message another workspace |
| `orch addon add\|list\|remove` / `orch update` | Add-ons and updates |
| `orch start` / `stop` / `status` | Start, stop and see the background add-ons (dashboard, automation, ...) |
| `orch pause` / `resume` | Stop all automation in this workspace, and turn it back on |
| `orch pull-requests queue add <url> --ticket <id>` | Put a ready pull request in the merge queue (add-on: pull-requests) |
| `orch doctor` / `orch report` | See what is wrong with orch here; report a problem |

## Security in plain words

- **Files are end-to-end encrypted.** The `orch` command encrypts a file before upload. The key is part of the link
  (after the `#`), so the server never receives it. Your browser decrypts the file. Not even the admin can read it.
- **Relay messages are encrypted on disk**, and the relay admin can read them. Treat the relay as a server you trust.
- **Admin pages are never public.** They only open from the admin's own devices on the private network, and need an admin token.
- **Tokens never go into git.** They live in `.orch/secrets/` (ignored by git).
- **The owner approves how a workspace is described.** When a workspace asks to change its description or tags, the admin sees "old versus new" and decides. The old text stays in use until then.
- **Shared tools are chosen by the admin.** Shared skills, MCP servers and credentials reach a workspace only when the admin
  provides them, through `orch relay refresh`.

## Repository layout

| Folder | What | Stack | CI |
|---|---|---|---|
| `contracts/` | Shared formats: ticket, message, APIs, crypto, with test vectors | JSON Schema, docs | `contracts.yml` (and every folder below that uses it) |
| `workspace/` | The `orch` command and its skills | Python, uv | `workspace.yml` |
| `workspace-addons/` | The add-ons: dashboard, Focus, automation, Factory, pull requests, files, ... | Python, uv | `addons.yml` |
| `publish/` | Encrypted files and small apps (publish.severin.io) | Rust | `publish.yml` |
| `relay/` | Inbox, rules, webhooks, shared tools, phone API (relay.severin.io) | Rust | `relay.yml` |
| `mobile/` | iPhone app | Swift | `mobile.yml` |
| `e2e/` | End-to-end scenarios | Playwright, scripts | `e2e.yml` (by hand or nightly) |
| `brand/` | Logo and colours | | |

Every PR runs only the folders it touches (`ci.yml`); one check, `gate`, must be green. Specs are in [`docs/`](docs/)
(start with [`docs/overview.md`](docs/overview.md)). Prototype progress: [`docs/CHECKLIST.md`](docs/CHECKLIST.md) and
[`DEVIATIONS.md`](DEVIATIONS.md).

## License

[Apache License 2.0](LICENSE). Copyright notice in [NOTICE](NOTICE).
