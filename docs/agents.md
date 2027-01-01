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
`orch run start` on a helper tool that is signed out starts nothing: it is refused with the waiting line and the
next step ("No helper started. Next: run <the tool's sign-in command>, then <the start command>").
orch refuses to start an agent when its home folder (`ORCH_HOME`, `~/.orch-tool`) is inside the start folder or under
the temp folder: the agent could then change orch's own settings.

Live sessions close by themselves after an hour of waiting (ten minutes once the ticket is in Review or Done); Continue picks the
conversation up again. Change the hour: `orch config set workspace.live_idle_minutes 120`.
A simulator or an Xcode build takes most of a computer for minutes. To keep them off this computer:
`orch config set workspace.ios_builds ci` (back: `here`). Every helper is then told at its start that builds and
tests of the iOS app run in CI only (only in a workspace that holds an iPhone app: an `.xcodeproj` or
`.xcworkspace` folder, or a CI workflow that runs `xcodebuild`, up to three folders deep), and orch refuses a helper's command that starts an iOS Simulator or an Xcode
build (`xcodebuild`, `xcrun simctl boot`, the Simulator app) with the name of the CI workflow to use instead. Only
a person changes the setting. It reads the command as text: a script that runs `xcodebuild` is not seen.
The helper sandbox (off by default, ORCH-4110) limits which files and addresses a helper reaches:
`orch config set sandbox.mode on` (`required` refuses a start this computer cannot limit), `sandbox.network
off|list|open`, and `sandbox.hosts a.example,b.example` for `list`. It is kept in the orch home, not in the workspace.
A ticket can only narrow it: `orch config set sandbox.network off --ticket <id>` (`workspace` follows the workspace
again). Only a person loosens it, in a terminal of their own. While it is on, every start
says what it limits. macOS and Linux limit it (Linux needs `bwrap`, bubblewrap); Windows says "Not limited yet".
`python -m orch.sandboxescape` shows which ways out are open on this computer.
On a Linux server a person can have each helper run in its own Kiri container instead of `bwrap`:
`orch config set sandbox.engine kiri` (`system` goes back). The limits are the same; the container has no capabilities,
a read-only root and no network but orch's proxy. It needs Kiri installed and your account in its group. Never on a
laptop and never with Docker: whoever reaches a container engine has as much as root. orch refuses to start the helper
when Kiri does not answer. `python -m orch.sandboxescape --engine kiri` tries every way out through it. Monitor sees a helper's
container as programs of its own, not as part of the helper's run; stopping the run ends the container.
While it is on, `orch copy make` and `orch copy update` work inside, but orch does not run the setup command of a new
copy: it says which one to run there first. The settings of agent tools and editors (`.claude`, `.vscode`, `.envrc`)
stay closed in the workspace and in the copy: a merge that changes them there needs a person. So do git's
hooks and settings, a hooks folder or further settings file those name (also in submodules and further working copies),
every link on the way there, the script a linked hook leads to, `.github/hooks` and the git folders of submodules.
Not closed: what a hook calls (`npm test`, a script of the project) and programs git's settings name (a file watcher
or filter in the project). Look at a helper's changes to those before you commit.
A helper that works in a copy of the workspace only looks into the workspace itself. A copy made in this run
gets that from the helper's next start on, so look at its changes before you open it in an editor. `orch lock` works across helpers. A lock another Linux process space holds
is freed only by its age (5 minutes), as nobody can see from outside whether its holder still runs.
Of the workspace's `.orch` folder a helper reads only named parts (tickets, the inbox with the messages that came in,
settings); secrets, recorded conversations, chats, messages on their way out, people and the add-ons' data stay closed. The folder above another orch workspace inside this one cannot
be moved while a helper works. On a Mac a helper copies folders file by file, never as one clone.
A workspace with more than 200,000 folders in it starts no limited helper: orch could not check them all. A folder orch
itself cannot open is closed for the helper too.
While it is on, a helper's orch commands work for its own ticket only: it reads other tickets, but changes no other
ticket or setting, makes no new ticket, starts no helper, sends nothing to another workspace, calls no add-on and cannot
answer its own question. The other tickets' files are closed to it too, on macOS and Linux: it changes, deletes and adds
none. On Linux its own ticket's file is read only as well: its orch commands send the change to orch outside the sandbox,
which saves it, so a helper there changes its ticket with orch commands and not in the file (the files it attaches it
writes itself). A session you bind to a ticket while it runs can attach files to it from its next start. Still open on
Linux: `.orch/run/tickets` and `.orch/run/pending` of every ticket (a ticket's run and the messages waiting for its
helper), so a helper there can change another ticket's run notes or put a message in its line; such a message starts
nothing, and the helper that gets it reads it as "not recorded", not as yours.
An answer it writes into a ticket's file itself sends, starts, merges and deploys nothing, and orch shows it, to you and
to helpers, as "not recorded by orch", not as yours: so does an answer that came from another of your computers. orch
acts only on answers it recorded. An answer from before the sandbox was turned on counts, so look at the answered questions
first when a helper worked without the sandbox. Stop the running helpers before you turn the sandbox off, also for a
moment: what one that still runs writes after that counts. An answer orch refused stays refused when you turn the sandbox
off.
When a limited helper's run ends, is stopped or crashes, every program it started ends with it, also one that put itself
into a session of its own. On a Mac orch finds them by the helper's sandbox, which they keep. If orch's own process for
a run was killed, the helper and its programs end at orch's next look (`orch run status`, the dashboard, the next helper
start) and always before the sandbox goes off. When orch cannot end one, or cannot tell, the sandbox stays on and orch says
why. Turning the sandbox off does not stop a helper that works right now. Programs left by helpers of an earlier orch version
are not found: restart the computer once after the update.
A folder you take back, or one of a ticket that is done, stays readable to a helper that still works until its run ends.
After an update to the first version that records answers, a workspace that had the sandbox on acts on none given before it. Read
those answers first: turning the sandbox off and on takes in every answer that stands in the files then, also one a helper
wrote. When you are not sure of one, leave the sandbox on and let the helper ask that question again.
A question orch asked outside the sandbox takes no answer once its text, its answers to pick, the facts under it, its card or
the workspace it names were changed in the ticket's file, and neither does one a helper made up there that only orch itself asks
(the card of another workspace, for example): "This question changed or can't be checked. Ask again." The same holds for the
way back (**Undo**, **Release anyway**) of a line about what orch did by itself. A question a helper asks with `orch ask` is its own
words, also when it corrects them that way.
A result goes back by itself only to the message orch made the ticket for, not to one a helper wrote into the file. The result of a
group's task goes only after orch set the ticket to Done here (your click, your phone, your terminal, or the Reviewer where you turned
it on) and only with the summary and the list of files it had then; Done written into the file sends nothing, and what orch tells about the task before that leaves the summary out. When a helper changed the summary after your
accept and nothing went out, open the ticket again and accept it again. Where you let helpers finish tickets themselves, no accept is
waited for. For all of this, what stands in the files counts when you turn the sandbox on, once at the update to the first
version that notes it, and once more after `helper-answers.json` was damaged and you deleted it: look at the open questions first then.
Not promised: a helper that asks a question itself chooses its words, so read what the card says will happen. On a plain question
the suggested answer and its reason are not checked, also when orch asked it: a helper may change both, so decide by the
question and its answers. What is inside a result file is not checked again between your accept and the moment it is sent
(seconds, longer while the relay is away). With sync, a Done that comes from another of your computers counts as given there, for
the summary and files it had there, and a card only orch asks can be answered only on the computer that asked it.
A pull request orch ever made a Merge card for is merged only by a person's own click while the sandbox is on, and those
from that time also after you turn it off: the merge queue checks it and asks with a new card, also when the card was taken
back or is gone from the ticket. When its repository was renamed since the card was made, the queue finds that out only
while the sandbox is on; what it found then holds after you turn it off too.
"Merge when green" counts while the sandbox is on only when orch on this computer recorded who switched it on, not when a
helper wrote it into the ticket's file. What was on when you turned the sandbox on, or at the update to the first version
that records it, stays on, also one a helper had written there by then: look at which tickets have it on. One switched on
on another computer works there. Here it counts once you allow it yourself with **Allow** (signed in on the dashboard, or
the `orch sync approve` line that `orch sync needs` shows, in your own terminal); otherwise the ticket says that it does
not count: turn it off and on again here if you want it here too. The line says which ticket and setting change, from what
to what; your Allow counts for exactly that, and a newer change asks again.
Not promised: on a ticket where you switched "Merge when green" on, the helper chooses which pull requests the ticket
names. Any of them that is green and has no Merge card can then be merged without asking you, also one that is not the
helper's own. Leave the switch off where you want to say yes to each one.
orch's settings are closed to a helper, so it cannot make its sandbox stricter either.
A helper that needs a closed folder or address asks for it with `orch ask <ticket> "<why>" --folder <path>` (or
`--address <name>`) and goes on with its other steps. The ticket shows what it was stopped at. **Allow for this ticket**
is a person's click only (someone who may start work); it holds for that ticket until it is done, and **Take back** ends it
(`orch answer <ticket> <question> --take-back`). A folder is to look only and opens when the helper starts next; an address
opens and closes at once. Hidden folders, your home folder as a whole, folders of the system and orch workspaces can't be
allowed. What the helper knows can also be sent to an address you allow.
While it is on, a helper also starts clean: only listed environment settings, a private folder of its own as home and
settings folder (your instructions, skills and plain settings copied in, never back; plugins stay out), and your
subscription's sign-in without the part that renews it (orch passes a renewed one on). It never gets your GitHub
sign-in. For git and `gh` make a fine-grained token on GitHub for this workspace's repositories only and store it:
`orch secret add github-sandbox --type token`. Store it again after a new project came into the workspace. orch refuses a token
that opens private repositories of other work; which public ones it may write, GitHub does not say.
Any number of helpers may work at once. To allow fewer, run `orch config set workspace.live_max 3`
(2 to 20; `none` is no limit again; while a number is set, Settings > Limits shows it too): the next start waits in line
until one is finished.
orch starts a helper by itself (a repeat, a wait that is over, a problem report) only while fewer than 3 helpers work
here, the ones you started counted too, and never while the computer is busy (or Monitor or Usage says new helpers
wait); the next waits in line. A free place is filled within a minute while
automation is on. A helper whose ticket is finished, or that only waits for GitHub, the merge queue or a review,
takes none of these places. Your own starts never wait for this. Change the
number: `orch config set workspace.auto_max 4` (1 to 20). `orch doctor` shows it and how many work now.

## Which model a ticket starts on

While you chose no model, orch picks one before every start: Sonnet first. It picks Opus itself only for a fact of
the plan, and the reason on the ticket names it: the kind of work is a draft or design, the ticket holds several
tickets, or 8 or more tasks are open. No word in the title or note decides. What a program cannot see (security, a
hard design) the helper judges from its own plan and moves the ticket up; orch also moves it up after two failed
checks in a row on one step or two early stops. A ticket never moves down once a helper ran on Opus. Your own choice,
or your rule for a kind of work (Settings, Model for each kind of work), always wins. Haiku and Fable are a person's
choice only.

## Taking turns on a shared thing

Helpers of different tickets that share one signed-in browser, one mailbox or one app deploy take turns:

```sh
$ orch lock take mailbox:support --wait 90s   # skip
$ orch lock free mailbox:support              # skip
$ orch lock list                              # skip
```

Names are `browser:<name>`, `mailbox:<name>` or `deploy:<app>`. A turn lasts 15 minutes (`--for`, at most 2 hours)
and never stays stuck: it ends when it is freed, its time is up, the helper session that took it ended, or its
ticket is in Review, Done or dropped. `orch publish app` run by a helper takes `deploy:<app>` by itself and gives it
back. A person is never held up and may free any turn. It works between the helpers of one workspace, and by
agreement: a helper that does not take its turn is not stopped.

## Start, watch and stop work

```sh
$ orch ticket new "Fix the invoice export"
$ orch check add <id> "Export the file"
$ orch run start <id>
$ orch run status <id>
$ orch run attach <id>  # skip
$ orch run interrupt <id>  # skip
$ orch run stop <id>
```

- `run start` starts the chosen agent on the ticket. Only one agent works on a ticket at a time. If one is busy, your text is
  queued and goes in when it is ready. `--agent <name>` uses another agent for this run.
- `run attach` shows the agent's live screen (a tmux session; on Windows orch's own terminal). `--watch` only watches. Detach with Ctrl+B then D; the agent keeps working.
- `run interrupt` stops only the current step (like pressing Esc in the agent); the session stays and waits for your next message.
  An agent that works one turn at a time has no step to stop alone: its run ends, and your next message starts it again.
- `run stop` ends the session. The work done so far stays on the ticket, and the conversation stays in the ticket's History.
- Sessions without a ticket (empty helper, chat helper, plain terminal, Manager) have the same two: `orch session stop <kind>` and `orch session end <kind>`.
- Add-ons (automation, Focus, the phone) start work through the same `orch run start`, so there is never a second agent on a ticket.
- An agent you started yourself in a terminal takes a ticket with `orch run claim <id>`; the command prints its next
  step. The claim ends by itself when the ticket goes to Review, is closed or is reopened, and `orch run done <id>`
  ends it sooner (before Review the ticket goes back to To do). After your answer, `orch run input <id>` reads it.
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

When tmux is updated while helpers run, their terminal server goes on with the old program, and macOS may no longer let
anything started in it read the workspace folder. orch looks before each live start: a server whose program was removed
or replaced, or that cannot read the folder, gets no new helper. The next one starts in a fresh server, the helpers in
the old one keep running, and the old one ends with the last of them. `orch doctor` names an old server that still runs.
A live start that dies at once says so right away; what its terminal showed last is in `.orch/run/logs/<run>-start.log`.

Windows needs nothing extra: it has no tmux, so orch runs the live session in its own terminal there (built on the
Windows pseudo console, in Windows 10 from version 1809 and Windows 11). It works like the tmux one: Focus shows the
live terminal, it fits the pane, a page can leave and come back without ending the helper, and `orch run attach`
opens it in your own terminal. Only a Windows older than that still works one step at a time.

## A live agent that waits before it starts

Some tools ask a question the first time they open a folder (Claude asks whether to trust it, and whether to add a
folder it is given). orch answers the trust question in the tool's own settings before a live start, for the folders
it set up for the run: the workspace, the run's copy of it, and the ticket's own copy folder. A helper that runs on a
stored subscription gets the same in that account's own tool folder. If the tool still shows one of these two screens
for such a folder, orch answers it there and says so in the ticket history. A folder orch did not set up is never
answered. orch only answers when the whole screen is the one it knows, its title and its options in their place: a
phrase somewhere on it can be a repository's own text, such as the name of a server in its `.mcp.json`. If the tool shows a screen that waits for a person, the run and Review show that question, not "working":
open the live session with `orch run attach <id>` and answer it.

Claude's question "This session belongs to another account" is answered by orch in a live helper: it continues on
the account in use now and then sends the message the question held back. One line lands in the ticket's history.
orch leaves it alone when a person pressed a key in that window in the last 10 seconds or automation is paused.

A helper that Usage starts on another account continues the earlier conversation only when that account holds it.
The account switcher keeps one tool folder per account and shares the conversations between them only while no other
session uses the account; when the conversation is not there, the helper starts fresh from the ticket, and the
ticket says so ("Started fresh from the ticket: the earlier conversation is not kept on <account>.").

Every agent run may use the `orch` command itself, so it can add tasks, tick them and write the summary.
