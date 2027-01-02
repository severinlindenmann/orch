# Chat (`orch chat`)

Chat is where you talk to your helper before there is a ticket. Ask a question, think something through, or hand
over work. A quick question stays a chat. When the work is clear, you turn the chat into a ticket.

## How to: from a question to a ticket

In the dashboard, open **Chat**.

1. Press **New chat** and write what you need, for example "Which customers have not answered our offer?". Add files
   with **Attach** (up to 10).
2. The helper answers. Under an answer you find **Copy**, **Try again**, **Good** and **Not good**.
3. When you have said enough, the helper asks whether to make a ticket and shows a **Make ticket** card. Only a person
   can press it.
4. You can also open a chat's menu and choose **Make it a ticket, space or epic** (an epic is a ticket with tickets
   inside it).

The same menu has **Rename**, **Pin**, **Copy link** and **Delete chat**.

Other things in the message box:

- **@** mentions a ticket, space, workspace, person or helper. A person is told on their paired phone, if they have
  one. A helper gets your words. A ticket, space or workspace gives your helper context.
- **Work on a ticket**, in the **+** menu, ties the chat to one ticket or space. **Leave** makes it a free chat again. For someone else's
  ticket, orch asks first.
- **Model for this chat**: **Auto** (orch picks for each message), **Fast**, **Best**, or Haiku, Sonnet, Opus by name. It
  shows only when your helper tool lets orch pick the model.

All your chats share one helper memory. The page shows how full it is and what a chat has cost at list price. When it
is almost full, choose **Start a fresh chat**; the helper can read the chat you came from.

Passwords: a password or key that a helper made is not written in the chat text. You get a card with **Copy** and
**Show** instead.

What you or a helper write in a chat or a question is saved as written: orch does not check it for passwords, so a
link or a key in a message never stops it. One exception: when your answer to a question holds one API key or token that
orch knows by its form, orch keeps it for that ticket and the answer shows only its name ([secrets.md](secrets.md)). On the way to a phone a password in it is shown as `[hidden]`, and a
ticket made from such a chat leaves that line out. Ticket texts, evidence, files, sends to other workspaces and
publish are still checked, and `orch ask` still refuses a question that asks a person for a password.

With a connected relay, your paired phones get the chat too. Without one, it stays on this computer.

## What the Chat helper may do

The Chat helper is more limited than a ticket helper. It can answer, look at tickets, add notes, tasks and links,
send text to connected workspaces, and keep a password card. It cannot approve, publish, close, drop, delete, answer
a question for you, or start another helper.

## Commands

Every command also takes `--json` and `--by`. **You** means a person only. **Helper** means a helper only.
**Both** means orch does not limit it to one of them. "Chat helper" says whether the Chat helper itself may run it.

### Talk

| Command | What it does | Who | Chat helper |
|---|---|---|---|
| `orch chat say [text] [--new] [--chat ID] [--file NAME]... [--mention KIND:ID]... [--on KIND:ID] [--anyway] [--model M] [--fresh CHAT] [--id ID]` | write in Chat. `--file` names a file already attached to the Chat ticket. `--on` sets what a chat works on. `--fresh` (with `--new`) starts from another chat | You | no |
| `orch chat say <text> --ticket T [--name NAME] [--work\|--talk]` | write in a ticket's chat; its helper is told. `--work`: a ticket in Review, Done or Won't do starts again with it (a closed one on a new branch). `--talk`: it stays as it is, nobody is told | You | no |
| `orch chat start T <message>` | start a finished ticket again with a message that stands in its chat | You | no |
| `orch chat unstart T <message>` | undo that start: the helper stops and the ticket is where it was. Refused once the helper finished a step, asked or linked something | You | no |
| `orch chat reply <text> [--reply-to ID] [--ref KIND:VALUE]... [--summary LINE] [--follow Q]...` | the helper answers. `--ref` adds a card (`ticket:`, `reference:`, `file:`, `proposal:`, `connection:`); `--follow` adds up to 3 follow-up questions | Helper | yes |
| `orch chat reply ... --ref proposal:<title> [--about TEXT] [--done-when TEXT] [--step TEXT]...` | fill in the Make ticket card (up to 8 steps) | Helper | yes |
| `orch chat reply --said [--reply-to ID] ...` | save the words the Chat helper just wrote as its message, which the person read line by line on the Chat page (ORCH-7021); a plain answer with no reply is saved when the turn ends | Helper | no |
| `orch chat reply <text> --ticket T [--summary LINE]` | answer in a ticket's chat (plain text only) | Helper | no |

### Your chats

| Command | What it does | Who | Chat helper |
|---|---|---|---|
| `orch chat chats` | the list of chats, newest first | Both | no |
| `orch chat show <chat>` | one chat's messages | Both | no |
| `orch chat name <chat> [title]` | rename (no title: its first words again) | You | no |
| `orch chat pin <chat> [--off]` | pin on top, or unpin | You | no |
| `orch chat delete <chat> [--undo]` | take off the list, or bring back | You | no |
| `orch chat seen <chat>` | mark as read | You | no |
| `orch chat rate <message> good\|bad\|none` | Good, Not good, or take it back | You | no |
| `orch chat again <message>` | ask for another answer | You | no |
| `orch chat card <chat>` | what a ticket made from this chat would say | Both | no |
| `orch chat make <chat> [--kind ticket\|space\|epic] [--title T] [--step S]...` | make the chat into one of these (default: ticket; `--step` is a ticket inside an epic) | You | no |
| `orch chat unmake <chat>` | undo that. The tickets become Won't do. Refused once work has started | You | no |
| `orch chat make-ticket <message> [--title T]` | press **Make ticket** on a helper's proposal | You | no |
| `orch chat pick [words] [--for at\|work]` | the **@** list (`work`: tickets and spaces only) | Both | no |
| `orch chat on <chat> <ticket\|space:ID> [--anyway]` | the chat works on it | You | no |
| `orch chat on <chat> --leave` | the chat works on nothing | You | no |
| `orch chat model <chat> auto\|fast\|best\|haiku\|sonnet\|opus` | the model it answers on | You | no |
| `orch chat meter` | how full the helper's memory is | Both | no |

### Days and ticket chats

A day in the history starts at 04:00 on the computer's clock.

| Command | What it does | Who | Chat helper |
|---|---|---|---|
| `orch chat status` | today's texts and the activity | Both | yes |
| `orch chat id` | the hidden ticket that holds Chat | Both | yes |
| `orch chat days` | the days that have texts | Both | yes |
| `orch chat day <YYYY-MM-DD>` | read one day | Both | yes |
| `orch chat list [--reader NAME]` | tickets with chat lines or an open question (reader: `you` if not said) | Both | no |
| `orch chat read <ticket> [--reader NAME]` | mark a ticket chat as read | Both | no |

### Password and key cards

| Command | What it does | Who | Chat helper |
|---|---|---|---|
| `orch chat keep <what it is> [--kind screen\|login\|key] [--row LABEL=VALUE]... [--secret-label NAME] [--until TIME] [--used-by WHO]` | keep a password or key, given on stdin (never as an argument). Default kind: `login`. Up to 4 shown rows | Helper | yes |
| `orch chat kept <id> end` | the connection is over; the value is removed | Helper | yes |
| `orch chat kept <id> show\|copy\|delete\|undo` | the buttons on the card, only in the signed-in dashboard. Undo works for one minute after Delete | You | no |

The value is one line of 8 to 4,096 characters. It is kept in the workspace's key store, outside the workspace folder.

### What came in (Inbox)

Texts, files, mail and calls that reach the workspace are listed here with the ticket they went to.

| Command | What it does | Who | Chat helper |
|---|---|---|---|
| `orch chat sorted [words] [--from X] [--ticket T] [--source S] [--since DAY] [--limit N]` | search the list. Sources: phone, workspace, webhook, call, computer, tool, mail, other. Default limit 20; 0 shows all | Both | yes |
| `orch chat sort [--max N]` | guess the ticket for items orch could not place (10 per run if not said) | Both | no |
| `orch chat guess <id> right\|wrong` | check a guess | You | no |
| `orch chat put <id> <ticket>` | put an item on an open ticket. Your put may start its helper; a helper's put only adds a note, and only for an item on no ticket yet | Both | no |
| `orch chat move <id> <ticket\|chat\|new> [--title T]` | move an item (`--title` only with `new`) | You | no |
| `orch chat points <file.json>` | split a call transcript into points, one per topic, each with a suggested ticket | Both | no |
| `orch chat daily [--day DAY]` | the daily card: what came in and where it went | Both | yes |
| `orch chat daily --post` | write yesterday's card in Chat, once (the automation add-on does this) | Both | no |

Guessing is off until a person turns it on with `orch config set workflow.sort suggest`. A guess costs a small model call, with at most 200 items or 1 USD a day.
Nothing moves by itself unless a person also turns a source on: Settings > Inbox, `orch inbox sort <source>... on|off
[--sure 80]`, or `workflow.sort_on`. Any source can be turned on at once. For mail, website forms (webhook) and tool
items the rule is "Only a clear booking code": an item goes to a ticket by itself only when a code of 6 or more
capital letters and digits stands on exactly one open ticket; a ticket key, a plain number or the model's guess stays
a proposal. Turning on a source from outside says once that a sender can be faked. The points command does nothing
while guessing is off.

The file for `points` looks like `{"id", "title", "transcript": [{"who", "at", "text"}], "link"}` (`link` is optional).

### Other workspaces

These need the relay. A message goes to a person in another workspace, not to your helper.

| Command | What it does | Who |
|---|---|---|
| `orch chat contacts` | the workspaces you can write to | You |
| `orch chat thread <workspace> [--sync]` | the messages with one (`--sync` fetches new ones first) | You |
| `orch chat sync [workspace]` | fetch and match messages (none named: all) | You |
| `orch chat send <workspace> <text> [--client-id ID] [--retry ID]` | send one. `--retry` replaces a failed message | You |

The Chat helper cannot run these four.

What you type here is a chat line, not a request: `docs/relay.md`, "A chat line, a request, an answer". An answer
to it comes back into this conversation and makes no ticket. A line
the other person types to you stays a line here too (no ticket, no card, no helper); **Move** under it makes a
ticket when it is work.

## Limits

| Thing | Limit |
|---|---|
| a message in Chat | 20,000 characters, up to 10 files |
| a message in a ticket chat | 8,000 characters |
| a helper's answer over 200 characters | needs `--summary` of at most 200 characters |
| a chat's name | 80 characters |

## The Manager

The Manager is not part of Chat. It is a helper you can talk to, one per workspace, and it looks after your tickets
and helpers: what is running, what waits for your answer, starting, reminding or stopping helpers, and tidying tickets.
It has the rights of a normal helper and starts a separate helper for real work on a ticket. It asks you before
anything that cannot be undone, costs money, touches production or is visible outside.

**Its page:** **Manager** in the dashboard's menu. Turn it on there. You see what needs you, what it did (with Undo),
what it used today, and its tasks with what each may do by itself: Off, Tells me, Asks first or Alone. Under **Cost**
you set the most it may use a day; without a limit it uses no AI and only tells you what it finds. While it is on,
Home shows a short report.

The **Helper watcher** and the **Reviewer** are tasks with one switch, Off or Alone. They are the same switches as in
Settings ("Start tickets by themselves"; for the Reviewer the ones under Review), and both work also while the Manager
is off. Off stops the task on this computer, also when a repeat runs it. Alone gives back what was on before, except
"Away for the night"; the first time it turns on only "Accept small finished work for me".

**Talk to it:** press **Talk to it** on its page (needs the Live page), or open **Live**, press **New** and choose **Manager**. Write in **Message the Manager**. It uses
paid helper time, which counts under the Manager's limit for the day when you set one.

Its session closes when it is quiet. The next one is a new conversation that starts with the Manager's memory page, so
no long conversation piles up. You can read and change that page. It does not count against the helper limit.

| Command | What it does |
|---|---|
| `orch manager start [--fresh]` | start it (made the first time). `--fresh` ends the open conversation and starts a new one |
| `orch manager stop` | stop it; what was said stays readable |
| `orch manager status` | is it on, what it used today, and the command to join it from a terminal |
| `orch manager limit [<dollars>]` | the most it may use a day; 0 means no AI. Only the owner changes it |
| `orch manager cost` | what it used today, per task |
| `orch manager memory [--set "<text>" \| --add "<line>"]` | read its memory page, write it new, or add a line |

These are not locked to a person, but the Chat helper cannot run them.
