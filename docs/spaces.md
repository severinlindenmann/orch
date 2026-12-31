# Spaces (`orch space`)

A space is one place for a bigger topic, such as "Summer camp 2027". It holds the tickets and the small to-dos of
that topic, sorted into **Now**, **Next**, **Later** and **Ideas**. It also holds a goal, an end date, notes and files.

A space never copies a ticket. The ticket stays on the ticket list and only says which space it is in.

## How to: plan a trade fair

In the dashboard, open **Spaces**.

1. Press **New space**. Give it a name ("Trade fair"), a one-line goal and, if you like, an end date. Press **Make the space**.
2. In **Work**, type in **Add a task and press Enter** and choose where it lands (Now, Next, Later or Ideas). This
   makes a to-do, a one-line item that is not a ticket yet. A pasted screenshot goes with it.
3. On the **Files** or **Links** tab, open **Space notes** and write who it is for, what matters, what to avoid.
   A helper on a ticket of the space, and the space's lead, get the name, goal and notes in their start text. A
   conversation that goes on hears of them again when they change or the ticket moves. The notes are background and
   never give a permission. The whole part is at most about 2,000 characters; the helper reads longer notes with
   `orch space show <space> --json`.
4. Add rows to **Run now** and press **Start** (the button shows how many, for example **Start 3**). Each to-do
   becomes a ticket and gets its own helper. You can set one to run after another. Rows over the limit wait for a
   free helper. A file that cannot go on the new ticket stays in the space, on a to-do named
   "Files left over from ...".
5. Questions from these tickets wait in the space's **Review** tab. Answer them there.
6. When the topic is over, open the **⋯** menu at the top right and choose **Finish space**. Open tickets stay
   on the ticket list, and you can open the space again later.

The same in a terminal:

```
orch space new "Trade fair" --goal "Stand, flyers and leads" --ends 2027-03-01
orch space todo "Trade fair" "Order the flyers" --stage now
orch space todo "Trade fair" "Plan the follow-up mail" --stage next
orch space run "Trade fair" d1 d2 --after d2=d1
orch space show "Trade fair"
```

**Lead helper.** A space can have one lead helper that keeps one chat for the whole space (the space's **Chat** tab).
You plan with it and it hears from the other helpers: when a ticket of the space asks a question or finishes, a report
appears in its chat. A report never starts a stopped lead; it waits for the next start. A lead started on an empty
space proposes a first plan, and you keep or drop each to-do.

## Commands

`<space>` is the space's name or id. `<item>` is a ticket key or a to-do (`d1`, `d2`, ...). Every command also takes
`--json` and `--by`. `orch space` alone is the same as `orch space list`.

**Who runs them:** orch does not lock these commands to a person, so you and ticket helpers can run them. The
"Usual user" column says who they are meant for. The Chat helper (see [chat.md](chat.md)) is refused all of them.

| Command | What it does | Usual user |
|---|---|---|
| `orch space new <name> [--goal TEXT] [--ends YYYY-MM-DD] [--icon EMOJI]` | make a space; a helper does this only when you ask | you |
| `orch space list [--all]` | the open spaces; `--all` shows finished ones too | both |
| `orch space show <space>` | its tickets and to-dos by stage | both |
| `orch space edit <space> [--name] [--goal] [--ends] [--icon]` | change these; `""` takes away the goal, end date or icon | you |
| `orch space add <space> <ticket>... [--stage]` | put tickets in, with their sub-tickets (stage: `next` if not said) | both |
| `orch space remove <space> <item>` | a ticket leaves the space and stays a ticket; a to-do is deleted with its files | you |
| `orch space move <space> <item> [--stage] [--before ITEM] [--to SPACE]` | change the stage, the order or the space (`--before` and `--to` not together) | both |
| `orch space todo <space> <text> [--stage] [--file PATH]... [--note TEXT]` | add a to-do (stage: `next` if not said) | both |
| `orch space todo <space> [text] --item d1 [--stage] [--note] [--file]... [--remove-file NAME]...` | change a to-do; `--note ""` takes the note away | both |
| `orch space todo <space> <text> --propose` | suggest a to-do for the first plan | helper (lead) |
| `orch space keep <space> [d1 ...]` | keep proposed to-dos (none named: all) | you |
| `orch space drop <space> [d1 ...]` | delete proposed to-dos (none named: all) | you |
| `orch space done <space> d1 [--undo]` | tick a to-do off, or open it again; tickets are finished on the ticket | both |
| `orch space notes <space> <text> [--add]` | replace the notes; `--add` adds to them | both |
| `orch space send <space> <item> [--model] [--agent]` | send a helper off on it; a to-do becomes a ticket first | both |
| `orch space run <space> <item>... [--after ITEM=OTHER]... [--model] [--agent]` | **Run now**: start several at once; ITEM starts when OTHER is finished | you |
| `orch space unrun <space> <ticket>` | take a waiting ticket out of Run now, with those that wait for it | you |
| `orch space lead start\|stop\|show <space> [--model] [--agent]` | start, stop or look at the lead helper (`--model` and `--agent` only with `start`) | you |
| `orch space reports <space> [--limit N]` | what helpers reported to the lead (newest 50; at most 200) | both |
| `orch space hold <space> [ticket...] [--agent]` | a lead takes tickets and keeps those it holds; no ticket named only keeps them | helper (lead) |
| `orch space release <space> [ticket...]` | the lead lets tickets go (none named: all) | helper (lead) |
| `orch space finish <space>` | close the space | you |
| `orch space reopen <space>` | open a finished space again | you |

`--model` is `haiku`, `sonnet`, `opus` or `fable`. `--agent` is the helper tool, if not the workspace's usual one.

You can also make a ticket straight into a space: `orch ticket new "<title>" --space "<space>"`. With `--space auto`,
orch picks the one space the ticket clearly fits.

## Rules and limits

**Stages:** `now`, `next`, `later`, `idea`.

**Helpers per space:** 3 at once, counting the lead as one. Change it with
`orch config set spaces.max_helpers <1-10>`. The workspace's own helper limit, Usage and Monitor still apply.
`send` is refused when there is no room. `run` keeps the rest in line, and they start by themselves.

**Run now:** at most 20 items in one go. If one of them cannot run, nothing starts. A ticket in Review or already
waiting cannot be run.

**One helper per ticket.** A lead that orch started does not hold tickets itself; it sends a helper off on each. A
lead session that a person started by hand may `hold` several. A hold ends after 30 minutes without another `hold`,
when the ticket is finished, or when the lead stops.

**Sub-tickets** are always in their parent's space. Add or move the parent.

**Finishing** is refused while a helper works on a ticket of the space. A finished space takes no new work, and its lead helper is stopped.

| Thing | Limit |
|---|---|
| name | 80 characters, different from other open spaces, not "auto" |
| goal | one line, 300 characters |
| notes | 20,000 characters |
| to-do | one line, 300 characters; note 2,000 characters |
| to-dos in a space | 1,000 |
| files on a to-do | 20, each up to 25 MB |

Names, goals and to-dos cannot contain `<` or `>`. A file must not be empty or come from inside `.orch`.

## Files

`.orch/spaces/<id>.json` holds one space. `.orch/spaces/<id>/files/` holds the files of its to-dos.
Like tickets, they stay out of your team's git.
