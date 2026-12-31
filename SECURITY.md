# Security, and what leaves your machine

**Short version:** your tickets are files in your own project folder, and orch has no account, no telemetry and no
server of ours in the middle. Relay and publish are optional, off until you turn them on, and run on a server you own.
Your agent (Claude Code, Codex, Copilot or another) still talks to its own provider, exactly as it does without orch.

orch is a working prototype. This page also says what it does **not** protect you from.

## What leaves your machine

| What | Where it goes | When |
|---|---|---|
| Prompts, code and files your agent reads | Your agent's own provider, under your account with them | Whenever your agent works, with or without orch. orch adds the ticket text to the prompt. |
| Tickets, tasks, proof, questions | Nowhere: plain files in `.orch/` | Only if you commit and push them, or turn on an add-on below |
| "Is there a newer version?" | GitHub; for the tools you use also npm, PyPI or Homebrew | With the dashboard on, orch's own version about once a day (a development build every 15 minutes). The question names the package, never your project. Installing and updating download from GitHub and PyPI. |
| Pull requests and their checks | GitHub, with your own GitHub login | Only with pull requests on your tickets |
| Messages, shared tickets, files, phone questions | Your relay server | Only after you connect a relay. With a phone connected, orch sends its ticket updates and results by itself. |
| Shared files and small apps | Your publish server | Only after you connect publish, when something is shared |
| The first words of a phone message (up to 120 characters) | Apple's push service, to show the notification | Only with a phone connected. [Details](#how-the-phone-connects) |
| A problem report (`orch report`) | Stays in your workspace | It goes to your relay only when you share it, or when your workspace is set up to share reports |

Other add-ons reach the services you point them at: **browse** opens the websites on a ticket's list, **sync** copies
to the storage you pick, **usage** asks your AI provider for your limits. Each add-on is off until you turn it on.

## What your agent may do

orch starts the agent tool you already have, as you, in your project folder. **orch is not a sandbox.** Two separate
things decide when you are asked.

**1. The permission mode** is passed on to the agent tool, and the tool enforces it:

| Mode | What it means |
|---|---|
| `ask` | The agent asks before it edits files or runs commands |
| `auto` (default) | The agent works on its own and its tool checks risky steps |
| `full` | The agent never asks, not even for risky steps |

See or change it with `orch config get workspace.permissions` and `orch config set workspace.permissions ask`. Tools
differ: Codex cannot ask while orch runs it, so in `ask` and `auto` it may change only this folder and has no network.
A command you add yourself ignores the mode. Details: [docs/agents.md](docs/agents.md#what-the-agent-may-do-without-asking).

**2. The questions on a ticket** are for decisions. By default the agent is told to ask you before something that:

- cannot be undone
- costs money
- touches production
- deletes real data
- people outside your workspace can see

Everything else it does without asking. `orch config ask-when` shows the list, and you can change it. This list is an
**instruction to the agent, not a lock**: a model can misjudge a step. For anything you cannot afford to lose, use
`ask`, keep production keys out of the agent's reach, and keep backups.

**Proof has the same limit.** orch refuses to finish a ticket while a task has no evidence. It cannot promise that the
evidence is right: look at it before you accept a result that matters.

## What your relay sees

The relay carries messages between your workspaces, phones and partners. You run it. Your workspace connects outward
over HTTPS; the relay opens no connection into your computer.

- **The relay's admin can read every message and file sent through it.** That is on purpose: it is not end-to-end
  encrypted. Use a relay run by someone you trust with that.
- Message texts and files are encrypted on its disk; who wrote to whom, when and about which ticket is not,
  and neither are workspace names. The relay also sees which version of orch you run. The encryption protects a leaked backup, not a server someone has taken over: the key is on the same server.
- Messages and files are kept for 90 days.
- The admin decides which workspaces may talk to each other. The admin page belongs on a private network.
- A message from another workspace is treated as data, not as an instruction. A new request or a handed-over task
  waits for a person here, unless you chose Always for that workspace. A reply about work you already share can reach
  the agent on that ticket by itself.
- Reading messages aloud is optional. When the admin sets it up, the text to be read goes to Deepgram.

## What your publish server sees

**Files are end-to-end encrypted.** They are encrypted on your computer (AES-256-GCM) before upload. The key is the
part of the link after `#`, which browsers do not send to the server.

- The server and its admin see an id, the size, the workspace and the end date. Not the name, not the content.
- Anyone with the whole link can open the file. Share it like a password.
- A link lasts 7 days unless you choose otherwise (up to 90 days, or permanent).
- A file link sent to your own phone carries its key, so the relay's admin could open that file.

**Small apps are not encrypted.** The server has to run them, so its admin can see their code and data. An app is
private by default: only people with its private link get in.

## How the phone connects

1. Your relay's admin makes an invitation for you. It works once, for 24 hours.
2. You open it on the iPhone. The phone gets its own token, kept in the iPhone's Keychain on that device only.
3. From then on chats, questions and answers go through your relay over HTTPS. The app reaches only the workspaces
   the admin gave you. One exception: when the admin set a dashboard address for a workspace, the app can open that
   dashboard directly, and you sign in there as in any browser.

A notification passes through Apple. It holds the workspace's name and up to 120 characters of the message or question,
with links cut out. The message itself may travel with it when it is short enough, so that the phone can check who
sent it. Do not put things in a question that Apple must not carry. In a browser, notifications are encrypted up to
that browser.

Voice is turned into text by a service your relay's admin runs. When there is none, the iPhone's own speech recognition
does it: on the phone where Apple supports that, otherwise through Apple. Lost your phone? Ask the admin to remove it on
the relay.

## The dashboard

It runs on your computer and by default answers only there (`127.0.0.1`). Opening it to other computers is a switch you
turn on; whoever opens it must sign in first.

## Secrets

- orch's own tokens live in `.orch/secrets/`, which git ignores.
- orch scans evidence and relay messages for known kinds of keys and tokens, and stops the save or send when it finds
  one. For publish it scans names and the note, **not what is inside the files**, and leaves out secret files such as
  `.env`.
- A scanner finds known patterns. It does not find every secret.

## What orch does not protect against

- An agent that makes a mistake or is misled by text it reads, within the rights you gave it.
- Other people or programs using your account on the same computer.
- Someone who controls your relay server.
- An add-on from somebody else: it is a program that runs as you. Install only what you trust.

## Report a security problem

Please do not post the details in public. If this repository's
[Security tab](https://github.com/severinlindenmann/orch/security) shows **Report a vulnerability**, use it. If it does
not, [open an issue](https://github.com/severinlindenmann/orch/issues/new) that says only that you found a security
problem and need a private contact, with no details. Fixes go into the newest version; older ones are not patched.

More: [how encryption is used](contracts/crypto.md) · [relay](docs/relay.md) · [publish](docs/publish.md) ·
[phone](docs/mobile.md)
