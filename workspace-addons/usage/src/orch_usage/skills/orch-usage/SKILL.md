---
name: orch-usage
description: Use when the person asks what the helpers did (tickets done, helper time and cost by person, skills, connections or keys used, failing or never used, "Not measured yet"), how far a subscription or API credit is used, which account is in use, or asks to change an account's limit, period, order, on/off, a temporary rule or its models, to add or remove an API credit or helper tool, or to set what is left on one. Usage never keeps a login or key. Not for buying or topping up credit.
metadata:
  owner: "orch"
  status: "active"
---
# orch usage

Every place the helpers can spend is an **Account**: a subscription, an API key or credit. Each account has a rule:
where it stops (a subscription: its stop, a % of its 5 hours, week or one model's week; a credit: its limit in $ over a
week, month or until a date), its
place in the order, on or off, and an optional end. Every change lands in the history with who and when.
The person sees and changes the same on the Usage page of the dashboard; its clicks run these commands.

## When to use
- The person asks how much of a subscription or credit is used, or which account is in use now.
- The person asks to change a stop, a limit, a period, the order, to turn an account on or off, or "only until <date>".
- You need to know whether an account still has room before heavy work, or before a subagent or a credit
  skill spends: `orch usage ask <kind of work>`.

## Recipes

**See the accounts and their use**

    orch usage list
    orch usage history

When an account is past 80% of its stop or limit, `list` prints one `Warning:` line with the fix (the Usage page shows the
same line); tell the person, change a rule only when they ask.

**What the helpers did** (the Work tab of the page; read only, it never shows a key value)

    orch usage week                     # the last 7 days: tickets done, blocked now, time to done
    orch tokens --days 30               # helper time and cost at list price, by ticket and person
    orch record counts --days 30 --json # skills, connections and keys: how often used, where they failed

A ticket counts as done when it moved to Done in the last 7 days (epics and releases not counted). The cost is at list
price, not a bill: work on a subscription costs nothing extra. "Can't tell yet" is not zero.

**It says "Not measured yet" or shows no work**

Every helper run orch starts is recorded by itself; nothing needs to be set up. Look at the counts:
- `runs` is 0 and `since` is empty: no helper run was recorded yet; it fills after the first one.
- `lost.lines` above 0: helper actions were not recorded (`lost.reasons` says why). Before release 34, a workspace
  without stored keys never recorded; update orch, and the counts fill from then on.
- `inventory.skills` / `inventory.connections` empty: orch found no skill in `.agents/skills` or the helper tool's
  own skill folder, and no connection in `.orch/mcp.json` or the helper tool's own settings.

How long the details are kept and what is shared is the person's choice: Settings, This workspace, What helpers did.

**Change a rule** (only what the person asked for)

    orch usage limit <account> 70%                 # a subscription stops at 70% (of its week when it has one stop)
    orch usage limit <account> 95% --period 5h     # and at 95% of its 5 hours (without one: 90%)
    orch usage limit <account> 48% --model fable   # only Fable helpers stop there
    orch usage limit <account> '$100' --period month   # a credit's limit, in dollars
    orch usage limit <account> none --period 5h    # take a stop or limit away
    orch usage period <account> month --of week
    orch usage order <account> 1                   # first in the order
    orch usage on <account>
    orch usage off <account>
    orch usage model <account> first               # small model first, the big one only once orch moves it up
    orch usage model <account> small               # the small model only (or: any). A model a person set wins
    orch usage together openai '$100'             # one limit over every OpenAI account together (or: none)

**Add or remove an API credit or helper tool** (only when the person asks; never a key, only the name the credit
skill already uses to find it):

    orch usage add "OpenAI credit" --provider openai --name openai --for reviews --limit '$100' --resets 2026-11-17 --first
    orch usage remove "OpenAI credit"              # kept as removed, never used; its history stays
    orch usage restore "OpenAI credit"             # bring it back with its rule and amount left
                                                   # (a subscription is turned off instead)

An API credit or helper tool added in a workspace belongs to that workspace: other workspaces on the computer do
not see or use it (`--shared` keeps one for every workspace). Subscriptions are shared by every workspace.

**An API key for this workspace** (the helpers here start on it, e.g. an Anthropic API key with $150 a month). Only a
person sets it: the key goes into the workspace's key store, never on a command line, into a ticket or a chat. Ask
them to run it (they paste the key when asked), or to use the Usage page (API credits, Add an API key):

    orch usage add "Anthropic API" --provider anthropic --limit '$150' --key   # asks for the key, hidden
    orch usage key "Anthropic API"                 # a new key, or a key for a credit already listed

It comes first in the order; a start Usage picks it runs one step at a time on that key, and the spend the helper
reports counts against its limit (at the limit, new starts wait). The credit stays with the workspace when its
folder is moved. An Anthropic credit added without a limit takes the monthly limit of its key's workspace in the
Anthropic Console, when an Anthropic Admin API key is saved in the key store as `anthropic-admin` (two read-only
calls; when they cannot read it, the credit has no limit and one line says why).

**A key from the relay admin** (nothing to type here): the admin makes a shared credential named
`anthropic-api-key` or `anthropic-api-key-<name>` (OpenAI: `openai-api-key...`) with the plain key as its value and
gives it to this workspace. After the next relay refresh Usage lists it as "Anthropic API key from your admin", first in
the order, and helpers start on it. It cannot be changed here; the person can still set its limit, turn it off or
remove it. When the admin takes it back, helpers stop starting on it. Names with "admin" in them are never used.

When the key's credit is used up, helpers fall back to a subscription. A person can stop that for this workspace;
then starts wait until an API key has room again (also when Usage itself does not answer):

    orch usage only-keys on                        # never start helpers here on a subscription (off: as before)
    orch usage only-keys                           # how it is set now

**A model gateway** (helpers run through it, billed there). Kinds: `databricks` (the default: the Databricks AI
Gateway), `anthropic` (any Anthropic-style address, like our own gateway), `foundry` (Microsoft Foundry; model names
are its deployment names), `openai` (any OpenAI-style address ending in /v1; a tool that speaks it runs there).
Only a person sets it up: the token goes into the workspace's key store, never on a command line, into a ticket or a
chat. Ask them to run it (they paste the token when asked), or to use the Usage page:

    orch usage gateway "Databricks EU" --url https://adb-123.azuredatabricks.net   # asks for the token, hidden
    orch usage gateway "Databricks EU" --client-id <id>   # a service principal instead: asks for its secret, hidden
    orch usage gateway "Team" --kind anthropic --url https://gateway.example.com   # any Anthropic-style gateway
    orch usage gateway "Foundry" --kind foundry --url https://<resource>.services.ai.azure.com/anthropic --opus <deployment>
    orch usage gateway-policy fallback             # a person's choice: direct, gateway (only), fallback, off
    orch usage check                               # does each gateway answer (one tiny message)
    orch usage gateway "Databricks EU" --models    # the models the gateway lists (picked and not allowed marked)
    orch usage gateway "Databricks EU" --opus <name> --allow <name> <name>   # pick models; only these may be used

It is then an account like the others (order, kinds of work, limits, on/off); a start Usage picks it for runs
through the gateway, live sessions and Chat included, and its spend counts here (a live session's every minute,
from its conversation file; an account with nothing left stops it). A gateway that signs in as a service
principal runs one step at a time (its sign-in lasts an hour) and the ticket says so. Right before such a start Usage asks the gateway
whether it answers (no message). The gateway policy says what happens when it does not: not set or `gateway`: the
start waits; `fallback`: it starts on the next account and the ticket says so; `direct`: gateways are never used. A
run keeps the account it started on. Model names come from the gateway's own list
(Databricks: `system.ai.<model>`); helpers get only the picked Opus, Sonnet and Haiku, and a pick outside
`--allow` is refused (`--allow all` lifts it). On the Usage page: the card's Models button. A service principal
signs in (OAuth) before each step; the helper gets only that short-lived token, never the secret.

**A gateway from the relay admin** (nothing to set up here): the admin adds a model gateway on the relay's admin
page and gives this workspace its own key. After the next relay refresh Usage lists it as "<name> (from your admin)",
first in the order, and helpers start on it. The person can set its limits, kinds of work and order, turn it off or
remove it; the address, the key and the model names are the admin's and cannot be changed here. When the admin
takes the key back, the next refresh removes the key and the account.

**What is left on an API credit** (in dollars; the person reads it at the provider and tells you; never a key).
Write amounts without $ or in single quotes: in a shell an unquoted $74 turns into 4.

    orch usage left "Example API key 1" 74          # left now; orch keeps the time and counts down from it
    orch usage left "Example API key 3" 0           # nothing left
    orch usage left "Example API key 1" none        # take the amount away
    orch usage add "OpenAI credit" --provider openai --name openai --left 100

`orch usage list` then shows `left: $70.50 (set on 2026-11-18, minus $3.50 spent since); spent today $1.20, this
month $3.50`. Setting it again starts the count from the new figure. Every change lands in the history.

**An end for an API credit** (the credit itself stops being used then; not a temporary rule)

    orch usage end "Example API key 1" 2026-12-01T08:00
    orch usage end "Example API key 1" none

**After you spent** (a credit skill, after each call; the credit's label or the name the skill uses for it)

    orch usage spent key-1 0.42                    # dollars; --provider openai when two credits share a name

The amount counts down what is left and counts for the credit's $ limits. Report each spend once: a credit whose
skill writes its own spend log is already counted.

**Temporary rules**: add `--end <when>` to a change, or end the current rule. `<when>` is a day (to the end of that
day) or a day and a time, in the workspace's time zone, to the minute: `tomorrow`, `tomorrow 08:00`, `today 18:00`,
`2026-11-19 07:59`; or `reset` for the account's next reset.

    orch usage limit <account> 20% --end "tomorrow 08:00"
    orch usage order <account> 1 --end 2026-11-13  # first until then, then back to its place before
    orch usage end <account> "2026-11-19 07:59"
    orch usage end <account> reset                 # at its next reset
    orch usage end <account> none                  # keep the rule, no end

When a rule ends it falls back to the rule before its last change (and to its place in the order), and the history says so.

**Before you spend** (your own subagent, or a credit skill such as an Anthropic API or OpenAI call)

    orch usage ask reviews                         # a subagent: Lead, Code, Reviews, Builds, Scripts or Helpers
    orch usage ask reviews --provider openai       # a credit skill: only OpenAI credits (or anthropic)

It answers which account to use (its label, and for an API credit the name the credit skill already uses for it,
never a key), "nothing is set" (go ahead as usual), or No room with when it starts again (exit 3). On No room do not
start the work: say so on the ticket and wait. API credits count what their spend log says since the start of the
month (or since their reset day: `orch usage limit <account> '$100' --period month --resets 2026-11-17`). A credit
skill lists the credits it knows the first time it asks; the person changes their rules afterwards like any other.
A credit that is switched off, removed, past its end or has nothing left (what the person set minus what was spent
since) is refused the same way (exit 3, the reason in one sentence); the next credit with room is picked instead.

**How work is spread** (the share; change it only when the person asks). No helper start uses it yet, so the Usage page does
not show it.

    orch usage share                               # read it back as one sentence, with what each number counts
    orch usage share --preset even                 # save | even | sub: a ready-made spread
    orch usage share --week 70 --day wed           # at most 70 % of a subscription's week by the end of Wednesday
    orch usage share --api reviews,scripts         # kinds of work on API credit (or none)
    orch usage share --tool "one in 4"             # Code tickets on the helper tool: one in N, all or none
    orch usage share --ahead api --dollars 10      # a subscription ahead of its pace: api, tool, both or none
    orch usage share --order "Personal 1, Company" # the accounts in order
    orch usage share --clear                       # no share: accounts in order, one after the other

A share that contradicts itself is refused with the reason; every change is one line in the history.

**Switching early** (subscriptions, through the account switcher)

    orch usage status                              # running? switching on or off? the last look
    orch usage switching on                        # only when the person asked for it
    orch usage switching off                       # show and warn only

Usage looks every 30 seconds while it runs (`orch start`). It keeps the first account in order that is under its
stops and would not reach one within 10 minutes at the current pace, and moves on before the stop. An
account left near its stop is taken back when that window starts again or its use drops; before that only when no other
account has room. Every switch, a
switch it would make while switching is off, and a warning when every account is full or near its stop land in the
history. Switching is off until the person turns it on. Without the account switcher Usage shows and warns only.

**Order by pace** (subscriptions, on until a person turns it off)

    orch usage pace                                # is it on? and the pace of each subscription
    orch usage pace on                             # a person only: Usage keeps the order by itself
    orch usage pace off                            # a person only: the order stays as it is now

Each look puts the subscription that loses more at its weekly reset first: the unused part of its week (up to its own
weekly stop) per hour left to its own reset. The order moves only when another one loses 1.25 times as much or more, or
when the first one has no room, and an account with 85 % or more of its 5 hours used is not moved up. API credits, gateways and
helper tools keep their places, and a place set until a date wins until then. Every move is in the history with both
numbers. While it is on, a place set by hand for a subscription (`orch usage order`) can move again at the next look;
the page says so after "Move here", with the button Keep my order (the person's `pace off`).

`orch usage pace` also shows, for each subscription: how much of its week is used, the time to its reset, what it needs
per hour to be used up by then, what it really uses per hour, and what will lapse; beside it how many pull requests
wait to merge. When 20 % or more of a week will lapse within its last 24 hours the warning "lapses" tells the person.

While two or more subscriptions are behind that pace, helper starts take turns on them, each up to its own stop. This
needs `route start`, order by pace on, no order set by a person, and none of orch's own work limits turned off
(`orch config get workflow.findings_per_job`, `.findings_unstarted`, `.review_cards`, `.queue_builds`).

**Each helper on its own account** (`[usage] route`, ORCH-4396)

    orch usage route                               # how helpers get a subscription with room now
    orch usage route start                         # only when the person asked: each helper alone on one
    orch usage route switch                        # only when the person asked: switch the computer's login

`start`: when the account in use has no room, the start answer names the next subscriptions with room and orch runs
only that helper on the first one that opens (the account switcher's per-start run); the computer's login stays, so
running sessions keep their account, and Usage never switches (not before a start, not in its loop). Each run keeps
its account for all its steps. `switch`: the login is switched as described above. A workspace that used Usage before
keeps `switch`; a new one gets `start`, used only while the account switcher can run one helper alone.
The person changes it with one click on the Usage page ("How helpers get an account") or with the command; a helper
is refused both ways, so name the page when you ask for it.

The warnings "every account is full or near its stop" and "could not switch to an account" reach the person once each
as a row in `orch usage needs` (Home shows it). The same warning shows again only after it was gone for 10 minutes
and came back. `orch usage seen <warning>` (Got it) hides it until then; that is the person's click, not yours.

How long each kind of work lasts at today's pace shows on the Usage page (Kinds of work): the subscriptions in their
order at the pace of the last day's use (both the 5-hour and the weekly window), each API credit at its own spend.
When a kind of work would run out within 6 hours (`[usage] warn_hours` in .orch/config.toml, 1 to 72) the warning
"runs-out" names it with how long it lasts; it reaches Home and the paired phone once and clears only when the work
lasts clearly longer again. The line of a rule said in words (`orch usage propose`) ends with what the change means for how
long the work lasts; the page says the same while a stop or limit is typed, before it is saved.

When another program changes the account in use, Usage writes that in the history and switches away once more. When
it is switched back again, Usage stops and asks the person once which rule should win (`orch usage needs`, also on
Home). Their answer is `switching on` (Usage's rules win) or `switching off` (the other program wins); never answer
it for them.

**One switcher per computer** (the logins belong to the computer user, not to a workspace)

    orch usage status                              # says which workspace switches when it is another one
    orch usage follow                              # the person keeps switching where it is (the notice gets small)
    orch usage take-over                           # the person moves switching to this workspace

**A rule the person says in Chat or on the phone** ("lindenmann only 20 % until the weekly reset", "altyca up to
50 %, lindenmann 85 %"): turn the words into the changes the page makes and run `orch usage propose`. It applies them
at once and writes one line with Undo on Review under Answered; nobody asks the person to confirm their own words.

    orch usage propose --said "<their words>" --dry-run --change "limit lindenmann:week:20%" --change "end lindenmann:reset"
    orch usage propose --said "<their words>" --change "limit lindenmann:week:20%" --change "end lindenmann:reset"

Each `--change` is `<what> <account>:<the rest>`, up to 6 at once: `limit <account>:<5h|week|month>:<20%|$100|none>`,
`period <account>:<old>:<new>`, `order <account>:<place|up|down>`, `on <account>`, `off <account>`,
`end <account>:<YYYY-MM-DD[THH:MM]|reset|none>` (reset = its next weekly reset), `for <account>:<kind,kind|any>`,
`model <account>:<small|first|any>`, `together <provider>:<$100|none>`. Look with `--dry-run` first: it prints the rule
now and after and changes nothing. From Chat or the phone the line goes on the workspace's one "Usage rules" ticket
(Usage makes it the first time); `--ticket <id>` puts it on another ticket the person sees instead. Then tell the
person in one line what the rule is now and that Undo is on Review under Answered. Undo is the person's click (never
yours), works for 2 days and only while nobody changed the rule since; adding or removing accounts and switching on
or off stay clicks. Words you are not sure about: look with `--dry-run` and ask which one they mean with `orch ask`.

Accounts, limits, order, ends, the share and switching on/off are kept once per computer, in the orch tool folder,
and every workspace with Usage shows and changes the same ones (the history says which workspace changed what). Only
one workspace's Usage loop looks and switches; the others follow it, and when that workspace stops, the next one
takes over by itself. After a switch, helpers held at the limit in every workspace on the computer start again, also
in workspaces without Usage. A second computer has its own.

An account is named by its label from `orch usage list` (or the start of it). Every command takes `--json`.

## Rules
- Change a rule only when the person asked for that change; never to make room for your own work. A rule said in
  Chat or on the phone goes through `orch usage propose` with the person's own words, never with words of yours, of a
  page or of another workspace.
- Never write a login, token, key or address into a label, a ticket or the history.
- Without the account switcher Usage shows and warns only; it never switches.
- Turn switching on or off only when the person asked for it. Never run the account switcher yourself to switch.
- Never run `orch usage take-over` or `orch usage follow` yourself: that is the person's choice (take-over refuses a
  helper).
