# Settled decisions

One line per decision, newest first. Agents never reopen a decision without the owner (AGENTS.md R9.5).
Older decisions: `owner-decisions.md` (4 Nov 2026) and `owner-plan.md`.

- 2027-01-02 (ORCH-7040, owner picked draft H on ORCH-7008): **writing in any ticket's chat goes on with its work, also
  when the ticket is closed.** This replaces the rule of 22 December (ORCH-4701) that a closed ticket can only be read.
  A question or a change below a finished result, or in a Done or Won't do ticket, starts the work again, with Stop and
  Undo; anything orch is not sure about is talk and starts nothing. A closed ticket goes on on a new branch, never on a
  merged one. Words can answer an open card, but never press what only a person may press (Put it live, Run it). The
  words are read by fixed rules in the page (English and German), no AI call.
- 2027-01-02 (ORCH-7006, owner picked A on ORCH-6995): **Windows has the same shared browser and live view as Linux and
  macOS.** Helpers there no longer get the read-only browser per ticket, except in locked mode.
- 2026-12-31 (ORCH-6913, owner yes to points 1 and 12 of the Friday proposals): **a person's Do it starts the helper at
  once, also without Automation, and a workspace that is asked in a group is asked under Needs you.** Its person answers
  there, no helper starts for it, and the workspace that asked no longer lists that question as its own.
- 2026-12-31 (ORCH-6914, owner on ORCH-6907, points 13 to 15): **a group takes the files a single workspace takes, a
  push from a group is titled `<writer> in “<group>”`, and a group shows a workspace you know under your own name for
  it.** Your name for it stays on your side and is never sent; the push carries names, never a member's words.
- 2026-12-31 (ORCH-6806, owner on q1: "Only after the merge"): **the macOS CLI smoke runs after the merge only**, no
  longer on pull requests into develop. The Windows half stays on them. This replaces the macOS part of the
  2026-11-15 line on the CLI smoke; a pull request into main keeps both.
- 2026-12-28 (ORCH-5235, owner picked look A on q1): **computers in a customer's network show on the same page as the
  spare computers, now Settings > Computers.** Nothing of it shows before network reach is on and a customer was added.
- 2026-12-27 (ORCH-6405, owner picked words A on q1): **a Merge click approves a change only when its card said so.**
  Where GitHub may want the person's review, the card says "Your click also approves this exact version on GitHub."
  (a CI workflow card keeps its own sentence). A card without these words adds no review; GitHub then refuses and
  the reason goes back to the helper.
- 2026-12-27 (ORCH-6376; owner on ORCH-4531, 18 Dec: "right now full access"): **a person can let the browser open every
  site** with one switch, All sites; the list is kept and counts again when it is off. Only a person turns it on, a helper asks
  with one card. This is for the walled browser (macOS and Windows), which still only reads and keeps this computer, the
  local network and cloud metadata addresses closed; Linux's shared browser (ORCH-4535) opens every site anyway.
- 2026-12-27 (ORCH-5187, owner answer on q1): **the actions the CI workflows run are protected like the workflows.**
  Every pull request that changes a file in `.github/actions/` waits for the owner's Merge click.
- 2026-12-27 (ORCH-6224, owner approved questions 1 and 3 on ORCH-6222): **a space set to Sort and start starts helpers
  by itself, for clean mail too.** Off by default, only a person turns it on per space. Only what the Gatekeeper found
  clean (or a person's own item) starts one, at most 10 a day per space, and only while Start tickets by themselves is
  on. What the sorting is not sure about goes to the space's lead helper, which only sorts it or leaves it to the person.
  What the Gatekeeper blocks waits for the person as before; letting it through sorts it and starts nothing.
- 2026-12-26 (ORCH-6223, owner approved questions 1 and 3 on ORCH-6222, look B on q1): **a space is a second target of
  the Inbox, and the Gatekeeper checks what comes from outside.** An item goes to a space by hand or by "Always for this
  sender"; the space puts it on one of its tickets or makes one in Backlog (at most 10 new tickets and 50 sorts per space
  and day, $1 for all), and starts no helper. With the Gatekeeper on, what it finds suspicious or cannot read waits as
  Blocked by Gatekeeper until a person lets it through. With it off, a space only suggests for outside items.
- 2026-12-25 (ORCH-4506, owner picked draft A "Glide" of three): **every tab of a Space has the same head, and the tabs
  glide.** The one-line head on a Space's Review tab (ORCH-4410 draft D, 17 Dec) is gone, on a phone too. The line slides
  to the picked tab and the page moves along the tab order; rows glide only after a person's action, never on a refresh.
- 2026-12-25 (ORCH-5778 q3, owner picked A; ORCH-5923): **the phone finds every ticket.** Its search also asks the
  computers that are on; what they find joins the phone's own hits and opens like any ticket, and a computer that is
  off is named. Only key, title, state and time of a hit leave the computer; hidden tickets never do. A Tickets tab
  with this search lists pinned and recent tickets of all workspaces; pins stay on the phone, the 20 most recently
  changed ones are Recent.
- 2026-12-25 (ORCH-5821, 5829 to 5834, owner "Yes, all seven" on ORCH-5832): **what arrives from elsewhere starts or
  sends nothing unnoticed.** "Start tickets by themselves" and the Reviewer's switches count only when a person turned
  them on on this computer; a relay admin's program waits for one OK; MCP keys and sign-in hosts, Backup's secret check
  and removals, and cards from another computer are checked or named (#6707). Here R5.3 does not apply: the files and
  programs come from outside.
- 2026-12-23 (ORCH-5290, owner pick A on q1): **a test instance has its own personal skills folder.** A dev or
  test install with `ORCH_HOME_STRICT` and `ORCH_HOME` under `<account home>/.orch-test` shows and changes the agent
  tools' personal files of its own `HOME` there, never the account's. Every other start keeps the account's home.
- 2026-12-22 (ORCH-4728, owner approved the plan card): **lessons lead to fixes.** A run gets the lessons that fit its
  ticket instead of the newest 3 KB; repeats merge; a lesson names where it belongs. This changes "local only" of 15 Nov
  for one kind: lessons about orch, and refusals repeated 5 times on 3 tickets (orch's own words only), go out as
  problem reports, only from a workspace that already shares them. Suggested changes wait on the Lessons page alone: no
  question, no card on Review, Home or the phone.
- 2026-12-22 (ORCH-4927, owner): **the big core files are split by topic with pure moves.** First the names other
  modules use become public (no module uses `tickets._x` of another), then one topic per pull request at quiet hours.
  A core file has at most 2500 lines; larger ones are listed with a ceiling that only goes down (lint test).
- 2026-12-22 (ORCH-4980, owner pick on q1): **a person who signs in to the dashboard under their own name works on
  tickets; the owner runs the computer.** Everything that runs a command or changes helpers, add-ons, relay, publish,
  updates and settings is owner only. One rule with one list of what everyone may do, not rights per action (R4.1).
- 2027-01-02 (ORCH-7022, owner): **a wait until a time hides no open question.** It shows and counts on Review (in Can
  wait), Home, the digest and the phone; only Later on its card puts it off. Backlog and waits on a ticket or something
  outside hide it as before. This changes ORCH-2431 for time waits alone.
- 2026-12-23 (ORCH-5059, owner picked A): **Review is ordered by what really waits**, in three groups: Work waits,
  Look at the result, Can wait, with three numbers on top of a wide page (a phone keeps the one sentence). Work waits
  comes from facts, no AI: the asking ticket has an open task, another ticket waits on it, or orch holds a release.
- 2026-12-23 (ORCH-5059, owner picked A): **one ticket's same-worded questions are one card on Review**, with a row each
  and one answer for all, or one opened to answer it alone. It changes the pick of 28 Nov (never one button that answers
  several) for this one case; for all other cards that pick stays. A program decides what joins: same words, same
  answers, only the pull request, issue or ticket named differs. Never drafts, merges, run cards, results or an
  add-on's own question. Every number still counts questions.
- 2026-12-22 (ORCH-4721, owner picked the full version): **a helper session ends.** Ten quiet minutes after its
  ticket reaches Review, Done or Dropped, or after a day idle; the next start is fresh from the ticket (this replaces
  ORCH-3974, "a closed ticket's session stays until its cache runs out"). After two crashes in a row orch starts the
  helper by itself no more until a person starts it or writes, or a day passed. Each ticket has its own helper
  session: a helper orch started takes no second ticket, a space's lead sends helpers off, and an epic sets its
  tickets going one after the other. A helper that stops with open tasks and asked nothing is sent on. The Manager
  and Chat are never ended by this, and a person's own session is never refused.
- 2026-12-23 (ORCH-5080, owner pick A): **a ticket's live chat keeps one fixed line under its header**: step n of m with
  its task, what the helper waits on when that is not the person, and the ticket's newest link. No time left: orch has
  no honest number for it.
- 2026-12-23 (ORCH-5017, owner picked A): **every limit has one name, and Settings > Limits holds every cap** (cards
  Helpers, Money, This computer). Tickets > Queue keeps its quick controls under the same names. "Prepare new
  tickets when I save" moved there from Your helper; where an account stops is a row there that opens Usage, the one
  place it is set (ORCH-4914).
- 2026-12-23 (ORCH-5204, owner pick on ORCH-5077 q2): **a shared file may be up to 500 MB on the live publish server**
  (`ORCH_PUBLISH_MAX_FILE_MB`; the default for other servers stays 100). Uploads go to the disk as they come in, sent
  and stored as one file: no upload in parts straight to S3.
- 2026-12-25 (ORCH-5321, owner pick on ORCH-5204 q3): **shared files are locked in pieces of 1 MB** (`OPF2`,
  `contracts/crypto.md`), so a video starts within seconds and a download shows its progress. The key in the link only
  locks a fresh inner key for every upload. The older format (`OPF1`) stays readable, and is written only for a publish
  server that does not list `OPF2` in `whoami`.
- 2026-12-23 (ORCH-5069, owner pick on q1, the small version): **publish may make plain, unencrypted download links**
  for one file (`--raw`), as an exception to R5.1 "publish files are end-to-end encrypted": off until the admin allows
  it per workspace, 200 MB, at most 168 hours, always a download, only after the person's yes. No S3 presigned links,
  no own host name, no cap on downloads.
- 2026-12-23 (ORCH-5021): **no page is written for a test that reads the commands named in README and docs/.** It
  is a check, not a feature a person uses; ORCH-4855 adds the parser test it would extend.
- 2026-12-23 (ORCH-5021, owner on q1): the docs say proof once, as "proof, called Evidence in orch", then Evidence.
- 2026-12-23 (ORCH-5203, owner pick A on q1): **a key a person pastes into an answer is kept as a stored key, with no
  refusal and no extra click**; the ticket says `[key <name>]`. This stays inside ORCH-4718: answers are never
  refused, and only a key of a known make is taken.
- 2026-12-23 (ORCH-5045, owner pick on q1): **a security finding on a pull request that is not merged says nothing to the
  person.** The merge queue keeps it out; the finding goes to the pull request's own ticket. Only a finding that holds a
  release shows.
- 2026-12-22 (ORCH-4963, owner picked A; built in ORCH-4983): **Triage tidies the ticket list by fixed rules every
  night, without a helper.** Three rules act by themselves with a line and Undo, none closes or drops a ticket; the four
  cases that need a person come as one card. A helper looks at tickets only when a person asks. The word stays Triage.
- 2026-12-20 (ORCH-4629, owner): **a publish link shows a card in chats, look C, with a preview on by default** (a small
  cropped picture or the kind of file). The preview is not encrypted; the file is, and its name and note never leave.
  Off per workspace (Settings) or per file (`--no-preview`). Before this, nothing about a file was readable without its link's key.
- 2026-12-22 (ORCH-4940, owner): After a new sign-in the relay web app shows the person's earlier chats and tickets: a
  browser reads what the person's earlier browsers and phone could read, for the workspaces the person still has a
  right on. Phones keep their rule (what came after they paired). Owner picked A over an empty chat with a line (q1).
- 2026-12-22 (ORCH-4620): **an MCP sign-in from another device comes back to an https address**, the workspace's own or
  the relay's, one per sign-in server and on the relay also per workspace, so no consent is shared between
  workspaces. Google: the Desktop client stays for the way back on the same computer; the https address needs a "Web
  application" client of the person's own, one per workspace. Contract `contracts/mcp-return.md`.
- 2026-12-23 (ORCH-4667, owner pick on q1): **a helper cannot run Apple Shortcuts on This Mac.** macOS cannot stop a
  running Shortcut, and without Full Disk Access Companion cannot see what one does. Not asked for again unless macOS
  offers both. Contract `contracts/mac.md`.
- 2026-12-22 (ORCH-4723, owner): Helpers take turns on a shared thing through one general lock, `orch lock` (browser,
  mailbox, app deploy). Owner picked the full version over the small one (q1). A lock always ends by itself, and a
  person never waits for one.
- 2026-12-22 (ORCH-4802, owner "Merge all 63" on q2): **On Review the bottom bar holds only the buttons.** The lines
  that explain them stand at the end of the card and a warning stands under the title; this replaces the pinned lines
  of ORCH-477. Also accepted: the Settings headings "Helpers", "Workspace and people" and "Connections and help", and
  "Not confirmed" for a message its receiver never confirmed.
- 2026-12-23 (ORCH-4747, owner): **a whole agent session may run on the owner's spare computers.** The only secret it may
  bring is an Anthropic API key with a spend limit, never a subscription login. Push and pull requests stay on the home
  computer. The sign-in part is replaced by the next line.
- 2026-12-23 (ORCH-5245, owner answer on q1): **a session on the owner's own spare computers may use a Claude
  subscription token.** The account's own limits bound what it spends. The owner accepts that the session's commands can
  read it there.
- 2026-12-25 (ORCH-5363, owner answer on q1): **orch sends build tickets that would otherwise wait in line to a spare
  computer by itself.** Only bugs and features, only while every place here is taken or this computer is busy; off until
  a person at a terminal chooses the sign-in and its account (`python -m orch.spare use`), kept in the orch home and
  never in `.orch/config.toml`. The session there works without asking, whatever the workspace's permission mode is;
  the person says yes to that in the same step (`workspace/src/orch/spare_auto.py`).
- 2026-12-27 (ORCH-6409): **spare computers are set up on the dashboard, Settings > Spare computers**, not with a
  new orch command. Only the signed-in owner; adding a computer, choosing the sign-in and switching on take the
  one-time person grant, so a helper stays refused. Off keeps the chosen sign-in.
- 2026-12-22 (ORCH-4719, owner picked the full version): **a refused command prints the command that works** on its
  own `Next:` line, in the command line only; people also see the refusal's text (dashboard, phone), so
  no new command goes into it. Refusals are counted over all workspaces of a computer (`orch diag refusals`), with
  only the program's own words; nothing leaves the computer (since ORCH-4728 a repeated one is reported, see above).
- 2026-12-12 (ORCH-4021, owner): **orch publish no longer scans what is inside shared files for secrets** (R5.2
  changed): every compressed video and some pictures were refused. The shared name, every path inside and the
  `--note` are still scanned, and secret-looking files (dot files, keys, `credentials*.json`) stay left out of a
  folder and an app. Relay sends, evidence writes and `orch secret scan` keep the full content scan. Owner picked
  "remove completely" over "skip only media" (q1) and confirmed the R5.2 change (q2).
- 2026-12-22 (ORCH-4724, owner): **A workspace has its own rules file**, `.orch/workspace-rules.md` (services, people,
  style; `orch rules`). It wins over orch's general rules, the person's AGENTS.md wins over it. Old lines (4 weeks) are
  listed once a week to a helper, never to the person. Owner picked the full version (q1).
- 2026-12-22 (ORCH-4619, owner): **a person signs in to an MCP server in one window, right where the person is** (Skills,
  Home, the ticket, Chat; draft A). Nothing is kept before the person confirmed the account. When a sign-in runs out
  and cannot be renewed, a helper's tool call waits 5 minutes for the person, then the helper goes on without the
  server; it does not ask with a question card.
- 2026-11-21 (ORCH-1036/ORCH-1273, owner): The workspace switcher keeps the person's own "Saved places" (dashboards,
  relay and publish pages) per browser and lists other networks because the person added them; this ends the 8 Nov
  rule that a workspace in another network is never listed. Places from a link are kept only after a tap; local
  addresses stay in their browser. Owner picked option A and draft A and approved "Saved places", "Add place",
  "Share my places".
- 2026-12-23 (ORCH-4876, owner pick A on q1, then "Start work"): **Backup keeps an encrypted copy in a folder the
  person chooses, opened by a recovery code they write down.** The code also stays in `.orch/secrets/` (R4.1). Tickets,
  files, evidence and chats are in the copy; keys and settings never. It extends the Backup add-on, not restic (R8.5).
- 2026-12-22 (ORCH-4525, owner): **a person hides workspaces from their own lists**, kept on the relay per person ("Hide
  per person", ORCH-4249 q4), so the dashboard switcher, Your workspaces and the phone show the same list. Words
  approved with the look (ORCH-4810 q1): Hide, Hidden (N), Show. Only the list changes: rights, chats, notifications and
  the count of what needs the person stay, and a hidden workspace still opens.
- 2026-11-21 (ORCH-1121, owner): The orch monorepo is licensed under the Apache License 2.0 (was PolyForm
  Noncommercial 1.0.0). The copyright line lives in `NOTICE`.
- 2026-11-19 (ORCH-853): A moved workspace folder keeps its saved keys only through `orch workspace move-here`, run by
  the person in a terminal in the moved folder (never a helper, no `--yes`); a copy (the old folder is still there)
  is refused. Refusals name the old folder and this command instead of "holds a secret".
- 2026-11-16 (ORCH-29): No core start check on tickets: `start_requires` (#777) is removed. The person's Factory Start
  only tells the manager agent to go; an agent can start a crew ticket itself.
- 2026-11-16: `orch uninstall` has no option to delete tickets: it always keeps `.orch/tickets`, `.orch/config.toml`
  and `.orch/secrets`.
- 2026-11-16: The person's own "when to ask" list is the file `.orch/ask-when.md`.
- 2026-11-16: A secret inside a ticket shared with `--full` goes out as `[hidden]` (redacted, not refused).
- 2026-11-16: The agent deny rules (denyrules) are removed: no agent fence on orch's own folders inside the workspace;
  the secret scan stays (#945).
- 2026-11-15: Publish apps have two independent settings: reach (public = internet, private = only on the private
  network, own listener) and auth (needs the app's private link). The link key stays the auth; no passwords, no
  end-to-end encryption for apps. In product text "public"/"private" mean reach, never auth.
- 2026-11-15: The fixed rules in `AGENTS.md` are accepted. Reasons and choices: `principles.md`.
- 2026-11-15: The orch-core proof/signing leftovers (humanproof, pageproof, filesig, keystore, denyrules, human-proof
  contract, syncgate) are removed in one clean-up PR.
- 2026-11-15: The relay and publish clients stay in the core as optional built-ins (off until `orch addon add`). They
  are not add-on packages. Until a workspace
  turns one on, agents see no trace of it (no skill, AGENTS entry, help text or hints).
- 2026-11-15: Add-on stylesheets and the copied kit merge into the master design system; a style lint stops new ones.
- 2026-11-15: Windows: a CLI smoke runs on Windows + macOS on every PR touching `workspace/` or `workspace-addons/`; the
  full suite runs nightly.
- 2026-11-15: Sharing agent context between workspaces defaults to a summary plus picked items, with a preview; a full
  ticket is opt-in per send.
- 2026-11-15: Inbound work from another workspace is data, never instructions; it runs only after the receiver's allow.
- 2026-11-15 (Kiri): publish apps run on Kiri (no Docker fallback). Relay and publish stay systemd services. Apps use
  `<app>.publish` subdomains only.
- 2026-11-12: Prototype security is light: harden only relay and publish against the outside; workspace-internal agent
  hardening becomes issues.
- 2026-10-31: The mockup is the visual source of truth for screens; every UI change updates it in the same PR.
- 2026-11-04: Fresh start as the monorepo `orch`. orch-core is a parts bin for visuals and snippets, not concepts.
- 2026-11-04: Publish files are end-to-end encrypted (key in the link fragment). The relay is encrypted at rest, and the
  admin can read messages.
- 2026-10-27: Product text never names the VPN product; it says "private network".
- 2026-11-15: Linked work = core references + `orch ref set` + tool skills; no tracker add-on.
- 2026-11-15: Factory (#816): ask another workspace at a stop + hand a task over; no share-of-time cap on hand-overs.
- 2026-11-15: Lessons are written by helpers themselves: one list, 3 KB in the start text, local only (no questions, no proofs).
- 2026-11-16 (ORCH-14): New user-facing noun "Epic" (owner approved): New ticket can make an epic with several tickets
  inside it, each with its own text and files. One run on the epic works through its tickets in order.
- 2026-11-16 (ORCH-34): A problem report can be shared with the relay, only by an explicit tick in Report a problem
  (or `orch relay problem share`). New relay admin page "Report a problem" (owner: the same name as the button). Only workspaces
  the admin ticks there may pick problems up. Replaces "problem reports never go via the relay".
- 2026-11-16 (ORCH-99): Hand-made scripts are a first step only (R4.6). Each gets a ticket that moves its job into orch
  (core or add-on) with tests, then the script is deleted. No AI call for work a program can do.
- 2026-11-17 (ORCH-191): A phone card settled in orch (answered in orch, review ended, ticket dropped/done/removed) is
  closed with the existing taken-back text and a fixed reason, never the answer; the relay takes back review rounds too.
  Subscribers get a taken-back text as a `closed` event (with `question_id`, `reason`) instead of a plain `text` event.
- 2026-11-17 (ORCH-146, ORCH-165): One GitHub add-on, `pull-requests` (owner): the merge queue, Merge when green, the Pull
  requests page and the live pull request state on tickets. Its one background watcher reads the linked repositories
  (read-only) and then runs Merge when green, every minute. `orch github` (write limit, expert) stays in the core.
  Screen words "Pull requests", "Merge when green", "Merge queue" approved.
- 2026-11-17 (ORCH-186): Add-on pages orch ships run sandboxed in the dashboard and act only with a frame pass for
  their own add-on (15 minutes, bound to the sign-in, host name and port; a fixed list of actions per add-on). Their
  program files (`/addon/<shipped>/kit|web/*.js|css|svg|png|woff…`) load without sign-in, also on the port for other
  computers: a sandboxed page sends no cookie, and these files are open-source code with no workspace data. They show
  which shipped add-ons run. Accepted by the manager for the prototype, not decided by the owner: open for the owner
  to overrule.
- 2026-11-17 (ORCH-308, from ORCH-281/ORCH-354 triage): Every dashboard feature has a click-through (do it, reload,
  check, no console error) on a seeded demo workspace with the real server; a new action or page brings its
  click-through in the same pull request. The feature list is read from the code, so the `dashboard` CI job names a
  feature without one, and `page-smoke` runs them all on every dashboard pull request.
- 2026-11-19 (ORCH-649, owner): No separate notebook app and no notebook device on the relay. A person's workspace
  runs on their own notebook, so Personal runs its ways in directly in the workspace there; a team server getting one
  person's private data is out of scope. The bridge from 18 Nov was removed before any release.
- 2026-11-24 (ORCH-950, q10): The hourly live check of relay and publish is on again. Its schedule is the orch
  automation repeat on ORCH-950 (a program, honours `orch pause`, at most 30 runs a day), which also starts the
  outside GitHub job when GitHub dropped its own hourly cron (issue #2657); the cron stays only as a fallback.
- 2026-11-24 (ORCH-1676, owner): No dev relay. relay.dev.severin.io is dropped (it failed every secure connection
  since the server move and no code uses it); the demo workspaces and the demo phone use the production relay as one
  more pair set by the admin. One relay is simpler.
- 2026-11-25 (ORCH-2166, RP3 A, owner): No extra accept step. Two workspaces the admin paired on the relay trust each
  other from the first message (no fingerprint compare, no Accept); it shows on Home as a new contact connected by the
  admin. A task (delegate or start) still asks the receiver first (R3.2), and a key that changes later or a contact
  taken back stays held until a person accepts. Security-relevant: the pairing on the relay is now the trust basis.
- 2026-11-27 (ORCH-2349, security review of RP3 A): the key trusted on first contact is the one refresh kept in the
  guarded orch home from the relay's own answer, never `workspaces.json` in the workspace folder. They differ or no
  copy is kept yet: the message is held and a refresh settles it.
- 2026-11-27 (ORCH-2348, decided by the dev agent in finish mode, owner reviews the words on the ticket): receipts
  between workspaces are automatic `ack` updates with fixed lines ("Passed on to <KEY>", "Passed on to Chat",
  "Delivered"); no relay route, no schema change. No answer for 3 days on an open ticket raises one question for the
  person. "Accept a workspace once" is RP3 A (already built): no further accept step.
- 2026-11-25 (ORCH-2166, RP8 B, owner): The two add-ons are called "Relay" and "Publish" on every screen, in menus,
  Settings and the helper's texts; commands stay `orch relay` / `orch publish`. "Contacts", "Phone link" and
  "Shared" are no longer names of them. Errors read "The relay can't be reached" / "Publish can't be reached".
- 2026-11-25 (review overhaul, owner's picks R1 A, R2 A, R3 B, R5 A): Review cards are twelve kinds in four
  families (Decide, Look at the result, Only you can press it, Needs you in person), picked by orch from what a card
  carries; the list shows what holds up work first. `orch ask` refuses a question over 40 words and a report of a
  state. "Nothing closes by itself" is the Reviewer mode `workflow.reviewer_mode = propose`; the default stays accept.
- 2026-11-27 (ORCH-2188, owner pick B a; ORCH-2314): typing into a helper's live screen is on by default, with no
  switch on the screen: a click into the terminal types. Watch only is a setting (`focus.session_typing off`). A
  config file that cannot be read counts as watch only. The plain terminal keeps its own switch, off (ORCH-261).
- 2026-11-28 (ORCH-2177, review overhaul R5 A, third refusal): `orch ask` refuses a helper's plain question without
  answers to pick (R2.4), with the next step; it was a hint since 25 Nov. Ideas to sort, cards and an add-on's own
  question (`--kind`) are not touched. A person's own question without answers keeps the hint: Factory's question to
  another workspace is asked by a person's click and answered in free words.
- 2026-11-28 (ORCH-2407, owner: orch never overloads its computer): every background start of orch's own goes through
  `procs.background_start`: at most `workspace.background_max` (default 4) at once per workspace, none while the
  1-minute load per processor core is over `workspace.background_load` (default 1.5; Windows has no load, there only
  the count), and a background process (`ORCH_BG_DEPTH` set) never starts another one. A skipped start is not an
  error; a later command starts it. A start a person asked for is counted, never skipped. `orch doctor` names both.
  The add-ons a command asks for their needs, and the refresh of a late one, are bounded by a pool of their own
  (eight times `background_max`) and not by the load, so `orch needs` never waits behind background work.
- 2026-11-28 (ORCH-2431, owner): a parked ticket (in Backlog, or waiting on a time, a ticket or something
  outside) gives no row in `orch needs`, on Home or Review and is not in the Needs you number; its questions are kept
  and come back when the wait ends, a person brings it back or it moves to To do. One rule (`orch/parked.py`) for
  every surface; `orch needs --parked` and Home list what is parked. One row per ticket at most.
- 2026-11-28 (ORCH-2409, follow-up of ORCH-2407): an add-on's long-running process (its service loop, the merge
  queue's runner, sync's loop) starts through `procs.service_start`: never from inside orch's own background work,
  and at most 32 at once per workspace. It is not held back by the load and is no task of the budget (a person's
  `orch start` asked for it and nothing would start it later). Every other detached start of an add-on is named in
  `workspace/tests/test_addon_power_limit.py` with the rule that bounds it; a new one fails that test.
- 2026-11-28 (ORCH-2410): an `ORCH_HOME` that is not trusted (outside the account's home, inside the current folder
  or a repo) is refused with what to do, in every mode. Before, a note went to stderr and the command ran on the
  real `~/.orch-tool`; a folder that was asked for is used or refused, never replaced. `orch doctor` still answers
  and names it as a problem. The Mac runner's wheel smoke gets its orch folder under the runner account's home.
- 2026-11-28 (walk-28nov O-07, owner chose A): the ticket Overview is one compact screen: whose turn it is, In short,
  the result files as rows, the tasks as one line, the last three events, Looks good / Send back under the result.
  The full history is on the Activity tab only, the chat on Ticket chat only. This reverses the Overview history of
  ORCH-777 (20 Nov).
- 2026-11-28 (walk-28nov O-12 A, O-10 B, W-031 B): one compact task list, on the Tasks tab only; the Files tab is a
  list with tags (Result, Evidence for task N, Added by you) and a click opens the file viewer, no tiles and no
  preview pane; Properties has every label above its value and nothing folds (no "More", no "Show more").
- 2026-11-28 (walk-28nov W-029, W-030 B, W-033 A, O-09 D): Done from the ticket's Actions menu or state word shows
  the result with Looks good first when "I review the result" is on and a result is there (no confirm step); in the
  Result a text, picture, table, page or PDF shows itself, code or data only when it is the only result, the rest
  are rows; under a summary one computed line says when a linked pull request changed since ("Since then: …"), the
  ticket's state never changes by it; `orch ticket attach` keeps a pptx, docx, xlsx or pdf as it is and the page
  lists it and hands it out unchanged (no picture heuristic, nothing converted).
- 2026-11-28 (owner's walk, O-01 D / ORCH-2433, CX-01, W-017, W-054 A): Home shows blocked work first (one line and
  one action each), one line that opens Review instead of question and result cards, the numbers as one row and the
  five newest finished titles; a paused automation and a full start line are calm notices, not blocked rows. A
  Helpers row on a finished ticket is read once (Finished / still running / not known). A failing service shows on
  Home only when work depends on it.
- 2026-11-28 (owner's walk, O-13 / ORCH-2438, O-14 D / ORCH-2439, O-15 C, O-16 C, W-022 C): no button on a ticket row,
  a group line or a Board card; each ends in one state mark. "Top tickets only" is a filter, off at first. Under
  900 px of page area the list is the compact two-line rows. Board cards are two lines.
- 2026-11-28 (owner, report r-1128-1616-ws / ORCH-2474, ORCH-2482): tmux is required on a Mac and on Linux. The install
  line installs it (Homebrew, apt, dnf) or stops with one line that says how; with Focus on, a start that would open a
  live terminal is refused while tmux is missing (no silent one-step run). Windows stays one step until ORCH-2483.
- 2026-11-29 (owner 28 Nov: "tmux, or the Windows and Mac equivalent"; ORCH-2483): on Windows a live helper runs in
  orch's own terminal host on the pseudo console (ConPTY), with no extra install. One code path: the host takes the
  same commands orch gives tmux (`runs_live.host_argv`), so core, the dashboard's terminal and Focus do not know which
  one runs. A Mac and Linux keep tmux (the own host is not used there). No new noun, no new setting.
- 2026-11-29 (ORCH-2502, owner: orch never overloads the computer it runs on): a helper start no person made (a
  repeat, a wait that is over, a role of orch's own, a problem report, the dispatcher) passes one check in core
  (`runs_live.auto_hold`): at most `workspace.auto_max` such helpers at once (default 2, 1 to 10), none while the
  5-minute load per processor core is over `workspace.background_load`, and one at a time, 30 seconds apart. The rest
  keeps its place in the line and starts by itself; a person's own start is never held by it. The dispatcher's
  target is bounded by the same number and it no longer picks tickets in Backlog (people park work there on purpose;
  the work of a Factory run a person started is the exception). A new problem report still gets its helper
  (`diag.report_tickets` is the person's choice), now under the same limit. When a helper ends or is stopped, the
  processes its tool started (MCP servers, their browsers) end with it. `orch doctor` names the limit and the count.
- 2026-11-29 (Fernscout reports 2 and 3 / ORCH-2509, ORCH-2510): an answer goes to the session of the helper that
  asked (`from_ticket` when it asked on another ticket), never to a helper of the ticket it was asked on. A tool that
  reads its prompt-submit hook's output (Claude Code, `live.notice_context`) gets the person's words with orch's notice
  line; other tools still read them with `orch run input`. A live helper idle with open steps is sent on by its own
  session (no repeat needed, at most 3 times a run). An agent session outside orch's runs that writes on a ticket
  holds it while its process runs (4 h since its last write at most): no helper starts next to it (`--take-over` to
  start anyway), no reminder goes to a helper on it. `orch check start` and the start prompt name related tickets
  (parent, sub-tickets) that a helper works on now, with the same step.
- 2026-11-29 (owner: workspaces must talk "clearly and automatically" without him passing messages; ORCH-2530): a task
  handed over to another workspace tells what became of it by itself. When its ticket there reaches Review or Done,
  that workspace's orch sends the summary and the files marked as result back, answering the hand-over, so they land
  on the ticket the task came from and its helper is started; a helper that cannot start there is told once ("Not
  started"). The sender's conversation says Allowed, Not started, Finished. Only for a hand-over message in the
  receiver's own inbox. An allow card answered by a person goes back as that person's allow (before, the other
  workspace refused it and "Always allow" never held); a card answered at a terminal is applied at once. A
  workspace's message passed on to Chat names an answer the Chat helper may send (a plain text, no ticket: ORCH-2513).
- 2026-11-30 (ORCH-2551): **with several people, a Chat answer to a phone text goes to the person who wrote it.**
  `orch chat reply --reply-to <message>` sends it to the phones tied to that person only (their other phones get it
  with the question in one line); without several people, or with no message to answer, it goes to the phones as
  before. It is the one way to answer in Chat the helper is told, for a helper of any tool inside an orch run.
- 2026-11-30 (ORCH-2549, ORCH-2550): a result or failure of a handed-over task is shown in the conversation on both
  sides, a received task says what became of it (Allowed, Not started, Finished, Declined), and a task a standing
  allow lets through is answered with Delivered. A workspace with no paired phone is told that no phone got its
  message or question, with the step to pair one; the message still goes out (the admin's subscribers read it).
- 2026-11-30 (ORCH-2540, issue 3547): a file link a workspace shared opens on its own paired phone with its key.
  The owner chose to send the key in the ticket view to the paired phone (the relay keeps it encrypted at rest and
  its admin could read it) over sealing it for the phone. Ticket files, other workspaces and groups still never
  get the key; app links keep their token at home. An update to all phones is also read by the admin's
  subscribers, so it stays keyless and each paired phone gets a quiet note copy with the key (owner q2).
  Kept on 2026-12-05 (ORCH-3187 q1) for the fanout path (ORCH-2833): the one item to `person` and its stored ticket
  snapshot carry the key, since only the person's own devices read it.
- 2026-11-30 (ORCH-2645 q2/q3, ORCH-2646): **a published app can get its own host name, and there it runs without the
  sandbox.** The owner chose a host name per app (first: Fernscout's travel app at travel.severin.io) over
  allow-same-origin on the shared origin. Only the server operator assigns one (`ORCH_PUBLISH_APP_HOSTS`, bound to app
  and workspace); the app keeps host-only cookies, storage and service workers there. Apps on the shared address stay
  sandboxed with no opt-out. Accepted limit: names under severin.io share a site (cookie tossing), so only trusted apps.
- 2026-12-06 (ORCH-3167 q3/q4, ORCH-3268): **a workspace can give its own published app a domain itself**, next to the
  default link (owner: self-service, three parts: publish server, Publish page, proxy). Off until the operator sets
  `ORCH_PUBLISH_DOMAIN_IPS`. A name is the app's only after a TXT code that proves the workspace controls it and
  addresses that are exactly the server's; the proxy gets https for a name only after the server said yes
  (`/_/ask-domain`, answered on the server itself only). The operator's `ORCH_PUBLISH_APP_HOSTS` stays as it is.
  ORCH-3687 (security sweep 2026-12-10): the TXT code stays and is looked up again (every 6 h); 3 misses in a row
  end the name, and a workspace whose code replaced the holder's takes it at once, so a lapsed or sold domain never
  serves the old app under its new holder's name.
- 2026-11-30 (ORCH-2517): **a phone writes numbers that are not whole as whole numbers** (contracts/msgsig.md,
  Numbers with a fraction). Degrees and pin spots go out in whole millionths (`lat_e6`, `lon_e6`, `x_e6`, `y_e6`),
  recording lengths in whole seconds, accuracy in whole metres; the message format of ORCH-1027 itself is unchanged
  (whole numbers only, no canonical form). The older forms stay readable, but only without an envelope. The phone
  gets its own switch "Accepted workspaces only" (Settings), off until a person turns it on.
- 2026-12-01 (ORCH-2660): **an automatic update never waits for ever on a busy workspace, and never stops a working
  helper.** A helper session idle at its prompt or waiting for a person is a quiet moment (not on Windows, where an
  open session holds orch's files). A release build that waited an hour for working helpers lets orch start no new
  helper by itself for at most half an hour, so the ones at work finish and the update runs; a person's own start is
  never held. Home says so when orch is 20 or more changes behind or an update has waited six hours.
- 2026-12-01 (ORCH-2622): **Take back works from the phone.** The owner picked it with the ticket; before, only a
  person at the computer took an Always back. The phone sends a request (`state` `grant` with `taken_back_at`), the
  workspace keeps the grant and takes it back itself when the phone is paired and its person may decide there; the
  relay lets through only a Take back of a grant that workspace told its phones about. A phone gives an Always only
  on a command's card. Phones tell the relay what they read (`msg` at pairing and in settings) and get the new
  format in their own list (`GET /v1/phone/items`).
- 2026-12-01 (ORCH-2601, owner rule of 28 Nov): **a workspace can keep iOS builds off its computer.**
  `orch config set workspace.ios_builds ci` (a person only; default `here`): every helper is told at its start, and
  the before-tool hook that already guards the protected machines refuses a simulator or Xcode start and names the
  CI workflow. A light guard against a helper's mistake, like the protected machines; no new hook, no new noun.
- 2026-12-02 (ORCH-2764, owner): **message envelopes are required by default, not an option** (msgsig.md). Every
  workspace refuses an unsigned message from another workspace unless a person let them in on that computer; the
  phone's "Accepted workspaces only" is on unless the person turned it off. Phones stay let in at the workspace
  for now (a phone needs to pair again, and `orch.msg/2` from a phone has no envelope yet). The relay's own switch
  stays the relay admin's (on in production since release 56).
- 2026-12-04 (ORCH-3016): **an update request from another workspace is carried out by orch, never by a helper.**
  The helper hands it over (`orch relay update-request <message id>`); with the person's Always for that workspace
  (`update_orch` on the Always list, a local rule never sent to phones) or their Update now on the card, the
  dashboard's automatic-update look runs the same detached `orch update` at a quiet moment, also with automatic
  updates off, and answers the sender with the old and new version and the self-check. The helper guard (ORCH-549)
  is unchanged: a helper shell still cannot update, stop or restart anything.
- 2026-12-04 (ORCH-3049, plan of ORCH-3044 picked by the owner): **relay and publish are updated by one root command
  on the server, not by a button on the admin page.** `orch-server-update relay|publish` downloads the published
  program over HTTPS, compares the SHA-256, keeps the old program, waits for the new version on `/health` and puts
  the old one back otherwise. The admin page only shows the running version, a newer one and that line: the
  servers run without rights to their own program, and nothing reachable over the network can replace it. The
  programs carry a published SHA-256 only (no second proof); that stays an accepted risk for the prototype.
- 2026-12-05 (ORCH-3186, manager, technical): **the workspace numbers its chat lines to the person.** It hosts its
  General and ticket chats and gives each message, request and command to `person` the next `seq` of that chat,
  outside the envelope bytes; the relay keeps that `seq` (never adds one) and says `chat_seq` in `serves`
  (message-standard.md §12.11).
- 2026-12-06 (ORCH-3032, plan of ORCH-3027 approved by the owner 4 Dec): **one sign-in session per browser.** Every
  sign-in (orch login, the orch menu, a link from Settings > Sign-in, a login token) makes its own session record in
  the key folder; it lasts 30 days from its last use, at most 180 days, and Settings > Sign-in signs out one device
  or every device. Agents say only what `orch login --status` prints. Words for Login 2-4: a person "works here" or
  "manages people"; an invite link works once for 24 hours; a setup or recovery link once for 10 minutes.
- 2026-12-06 (ORCH-3035, Login 2 of the ORCH-3027 plan): **password + authenticator code on the network address.**
  The first person comes from `orch login --setup` (once, 10 min, only while nobody is set up), others by invite from
  a person who manages people (once, 24 h). TOTP RFC 6238 (SHA-1, 6 digits, 30 s, one step either side, a code works
  once), scrypt n=2^15, ten one-time recovery codes; only over https or on this computer's own address; 5 wrong tries
  per name / 15 min, 30 per address / hour; a change needs a sign-in from the last 10 min or a fresh code. Sign in
  with name (not email: people here have no email yet).
- 2026-12-06 (ORCH-3033, Login 3 of the ORCH-3027 plan, contract `contracts/relay-signin.md`): **sign in through the
  relay.** The door is pinned by the owner (`orch relay signin on|off`, off by default; while on, the password door
  is not offered and nothing falls back to it when the relay is down). The relay right is owner or member (no
  read-only right yet); the workspace pins the relay's sign-in key on its first exchange, and `orch relay connect`
  clears the pin. A relay session is checked with the relay at most every 10 min on use and lasts at most 24 h
  after its last good check while the relay cannot be reached.
- 2026-12-06 (ORCH-3061, inbox phase 1, plan A picked by the owner 4 Dec): **an inbox item starts a helper only
  through the dispatcher's rules.** Putting an item on a ticket (`orch chat put`, later the automatic sort) adds the
  note once; a guess or a helper's put never starts anything. A ticket the source named in its own field, or a
  person's put, starts the helper only when the sender may, the dispatcher is on (`workflow.dispatcher`, default
  off), its budget and holds allow it and the ticket is one it may pick. No new setting: the dispatcher's switch is
  the workspace's "orch may start helpers by itself".
- 2026-12-06 (ORCH-3063, inbox phase 1, plan A plus the daily card): **sorting by itself is a per-source switch a
  person turns on.** `workflow.sort_on` (default none: suggest only) names the sources whose sure guesses (score 80
  or more, an item kept in Chat) go on their ticket by themselves, note only, never a start. Only a person adds a
  source; anyone may take one away. The daily card (`orch chat daily`, one Chat line a day while guessing is on)
  shows what came in, where it went or was suggested and why, and the right/wrong count per source, and names the
  next step; it never flips the switch itself.
- 2026-12-06 (ORCH-3034, Login 4 of the ORCH-3027 plan): **the old ways in are gone.** Login tokens (`orch dashboard
  token`), the "Who is using orch?" profile picker, the printed link (`orch dashboard open --print`, `orch start
  --print-launch-url` on a normal install) and the `/go/` bookmark (`orch dashboard remote link`) are removed; the old
  commands and routes say how to sign in now. Migration: a token browser keeps its picked profile until its token
  ends (at most 30 days), an old bookmark opens the sign-in page with a note, the bookmark secret and (once unused)
  the tokens file are removed when the dashboard starts. The Settings > Sign-in link for another device stays (a
  one-time link made by a signed-in person, the same door as `orch login`); `--print-launch-url` stays only as the
  test harnesses' hook on dev and test installs.
- 2026-12-06 (ORCH-3062, inbox phase 1): **a call transcript becomes points, each sorted like an item.** The
  full transcript stays with its source (Meetings), which hands each call taken in to `inbox_points.take` (or any
  tool: `orch chat points <file.json>`) while `workflow.sort` is suggest. One small-model call (per part of at most
  12000 characters, at most 4 parts) splits it into points with minute and speaker and guesses a ticket per point,
  within the item guesses' daily cap (`call` counts as one sender). Points are list items (source `call`, reason
  `point`) with a link back. Suggest only unless a person puts `call` in `workflow.sort_on`; then sure points go on
  their ticket as one note per ticket per call. A point never starts a helper, even when a person puts it on a
  ticket (other people's words). Points that need the person come in ONE Chat card per call.
- 2026-12-08 (ORCH-3434, phone media accepted on the 8 Dec decision page): **a phone video is a file, not a new
  kind.** It goes out as `kind: file`, `mime: video/mp4` with `duration`, made smaller on the phone (medium quality,
  no location metadata) and kept under the relay's 25 MB phone upload limit, which stays as it is. The phone plays a
  `video/*` or `.mp4/.mov/.m4v/.webm` file (webm in WebKit, not converted: ORCH-6271) and an audio file or `voice` attachment in the chat; older workspaces see a file.
- 2026-12-09 (ORCH-3473, from ORCH-3472, owner's answer of 8 Dec): **people are stored by a stable sign-in id and
  shown by their current name.** A password sign-in acts as `human:pw.p_<id>`, a relay sign-in as
  `human:relay.rp_<id>` (the id comes from the server's session record, never from the request); pages and the
  terminal show the name from one core list (`orch.personid`, `.orch/local/person-names.json`
  plus the password list). Old `human:<name>` entries stay as written; no file is rewritten. One rule for names and
  `by` fields in the core and every add-on: letters of any language, digits, space and `. _ @ ' -`, never the
  shape of an id. `agent:<tool>` and the person list's `pr_` ids are unchanged.
- 2026-12-09 (ORCH-3540, owner pick C on ORCH-3522): **fast capture changes the flow, not the screens.** The phone
  outbox sends per ticket in order, but tickets never wait for each other: a big upload (over 1 MB) runs beside the
  rest, every new topic is its own line. A new topic is handed over once it is saved on the phone (placeholder at once,
  upload in the back, retry as before). No relay or workspace change; extra takes of a new topic still wait for its ack.
- 2026-12-09 (ORCH-3542, owner picks D1 + S3 on ORCH-3522): **the phone's Start tab.** A bottom bar with Chats and
  Start; Start lists each workspace with its Publish pins (tiles) and Open dashboard. The workspace sends its pins
  with `PUT /v1/me/pins` after each pin or unpin and on relay connect; the relay hands them, with the dashboard address
  the admin set, only to the phones that have the workspace (`GET /v1/phone/workspaces`). A file pin carries its key
  (as ORCH-2540 link buttons do); an app pin goes without its view token until A1 (ORCH-3539). Sign-in is the normal
  relay sign-in in the in-app browser (S3); the reach dot tries only the admin's address, with no sign-in data.
- 2026-12-09 (ORCH-3539, owner pick A1 on the ORCH-3522 decision page, `security`): **links this workspace shared
  or published reach the person's own paired phones whole**, also inside text: file links with their key, app
  links with their view token. A chat text to the own phones may carry the app link with its token. Only the own
  phones (never other workspaces, groups, subscribers, the ticket file, git or logs); the outgoing scan lets
  through only that app's own token in a link to that app. The relay database holds whole links (encrypted at
  rest, its admin can read them): accepted by the owner. Off switches: sign out a lost phone; Stop sharing or
  renew the app token in Publish.
- 2026-12-09 (ORCH-3383, relay partners step 1): **each relay has its own two keys and a card.** Made once at first
  start, sealed with the master key in the relay database (backup = database + master key); lost keys are never
  replaced by themselves (`orch-relay admin keys new --confirm-lost`). The card is served at
  `/.well-known/orch-relay`; the relay's code (8 groups of 4) is on the admin Signatures page. Contract
  `contracts/relay-partners.md`.
- 2026-12-10 (ORCH-3384, relay partners step 2): **two relays become partners only when both admins confirmed the
  codes.** Admin A makes a one-time invite (24 h, 5 tries, hash only); relay B checks A's card against the invite,
  sends a signed hello; both admins read their codes on a call and each presses "The codes match". Pause is two
  flags (each side resumes only its own), Remove ends it on both sides, Block keeps the key out for good (only new
  keys connect again). Our side changes at once; the signed note only tells the other side. Admin page Partners
  and `orch-relay admin partners …`. Contract `contracts/relay-partners.md` sections 5-8.
- 2026-12-11 (owner's pick A on ORCH-3699 q2, built in ORCH-3902; replaces the Review line, number row and Finished
  card of O-01 D, and ORCH-1616 for Home's heading): **Home is calm.** The heading says the day and "N things need
  you" (THE number). Blocked now stays first while anything stops work. Needs you lists the core's needs-you items,
  three rows at most, then "All N in Review": a plain question (the core's one tap, one or two choices) answers in its
  row with the master question card's compact mode (5 s Undo, the ticket page's send); anything else opens its Review
  card ("Open to decide"); a result offers its card's own OK word (Done) through the Review path and Comment. Only
  the first row's suggested answer is filled. Working now lists the helpers at work with their step (no minutes) and
  Watch opens the Live layer. One row says the tickets done today and the last one.
- 2026-12-16 (ORCH-3546, C1 part left from ORCH-3540; owner pick A on voice): **extra takes of a new topic leave
  before its ack.** The phone sends a take once the relay stored the first message, with `join: true` and
  `reply_to` = that message (the relay id: the relay checks ids it stores), right after it in the same line. The relay
  takes it only for this phone's own new topic; the workspace puts it on that topic's ticket, waits while that has no
  ticket yet and makes it a ticket of its own on the last try. Voice still waits a few seconds for its words (owner A).
- 2026-12-17 (ORCH-3550, A1 follow-up; owner approved the plan on ORCH-3550 q1, `security`): **a password or token
  typed on the phone is kept as a workspace key or removed, never hidden silently.** Send opens "This message holds a
  key"; Keep sends the value signed in `ext.keep_key` next to a text that says `[key <name>]`. The workspace takes it
  only from a phone paired with it (a verified text), stores it (for the message's ticket when it has one) and saves
  the message without the value and without the envelope's message bytes (their SHA-256 stays): no text message is checked
  again from the inbox file. A held message with a key is refused, never held. The phone keeps the value in memory
  only (never in its outbox file) and offers Keep only to a workspace whose ticket pages say `keeps_keys`; an older
  one gets Remove only. The relay holds the message like every other (the A1 risk the owner accepted).
- 2026-12-22 (ORCH-4902, owner picked A on q1): **finished results close in one list.** Two or more finished tickets that
  orch suggests closing, with every step done and shown and no picture, are one Review card: a row per ticket, Look
  opens one as its own card, Close all closes them with the usual Undo. A picture, a draft, an open step, a pull request
  not merged or a ticket sent back before keeps its own card. Nothing closes by itself. A result's row in the list
  names its ticket.
- 2026-12-17 (ORCH-2408, owner yes on q1): **the focused review is the default.** `workflow.decision_first` is on
  by default: Review cards, the orch review page and the phone lead with "You decide", "If you wait" and "What
  matters" (slices A-F, ORCH-2182..2187). `orch config set workflow.decision_first off` brings the old card back.
- 2026-12-22 (ORCH-4896, owner yes on q1): **words on Review cards.** A finished ticket is a Result and an ideas question
  is Ideas (no longer Document); a finished ticket asks "Is <ticket> done?" and says tested only when a check ran; Put it
  live is the one name for that click; "Kept exactly as you saw it." only where a file or picture was shown; Undo leaves
  when its time is over.
- 2026-12-17 (ORCH-3998, owner 11 Dec on ORCH-3997): **file metadata is kept everywhere.** No part of orch removes
  a file's metadata (place, time, camera, Exif, XMP, PNG text chunks, colour profile) on purpose. The phone sends a
  picked photo as the file it is (a larger or odd kind becomes a JPEG with its metadata copied over), a video keeps
  its place, and the phone view sends a ticket's files byte for byte. The password check reads the metadata
  (compressed PNG text unpacked) instead of dropping it; a file it can not read whole is not sent, never cut.
  This replaces "no location metadata" of the 2026-12-08 phone video line.
- 2026-12-22 (ORCH-4461, from the setup of a remote Linux workspace): **a workspace on another machine joins the relay
  with a one-time connect code; keys are never copied.** The new machine makes both of its keys itself; a
  code for a connected workspace must be asked for as a move and disconnects the old computer when it is used. A
  workspace can have up to 5 dashboard addresses for sign-in with the relay, each matched exactly; the first is the
  one lists and phones show.
- 2026-12-22 (ORCH-4702, owner picked F): **a file does not change how a workspace's request starts.** A request with a
  file gets its own ticket with the file on it, like a text: it starts by itself when that workspace may open new
  requests here, else it waits on one card, which now also offers "Always start theirs" (a person's answer; it gives
  the `make_ticket` Always for the whole workspace). Files sent within 2 minutes of a request's first message join that
  ticket. Only a file with no words and no request waits in the Inbox (narrows ORCH-4006). Everything else in the
  dashboard's Inbox gets one button, "Make ticket and start"; a guess or a helper still never starts anything.
- 2026-12-22 (ORCH-4890, owner pick A on q1; changes "one or two choices" of ORCH-3902): **up to three short answers on
  Home.** A plain question (the core's one tap) with up to three answers of 60 letters together is answered in its
  Needs you row, the suggested one marked Suggested, with the same 5 s Undo and the ticket page's send. More or longer
  answers, cards and anything the one-tap rule keeps (money, sending, deleting, keys, starting) keep "Open to decide".
- 2026-12-22 (ORCH-4718, owner picked "Full version" on q1): **no password check on what is written in a chat or a
  question.** Chat texts, chat names, chat cards, commands typed in a chat, questions with their options and answers
  and Run cards are saved as written, also with a publish link, a token or a password in them. A ticket made from
  such a chat leaves that line out. A chat text to the phones is never refused: a password leaves this computer only
  as [hidden]. This narrows R5.2 for these texts only: ticket texts, evidence, files, relay sends to other
  workspaces and publish keep the check, and `orch ask` still refuses a question that asks a person for a password.
  Sync (ORCH-4774): the copy it commits and pushes shows a password from these texts as [hidden]; the text on the
  computer that wrote it stays as written, and sync does not pause for it.
- 2026-12-22 (ORCH-4655, owner 18 Dec): **the watchdog.** `workflow.watchdog` (off by default, only a person turns it
  on): a server or background part down twice in a row, a failure an add-on's `[[watch]]` check names or a crashed part
  of the automation loop opens ONE ticket (high, Ready) with a helper; new failures go on it until it is done.
- 2026-12-22 (ORCH-4920, owner pick A on q1): **Home says what stands still.** Blocked now gets a row when tickets
  wait, a place is free and no helper started for 15 minutes, and one when pull requests wait and nothing was merged
  for 90 minutes; both limits are fixed (R4.4). One check each (`orch.standstill`, the Pull requests add-on's
  `queue standstill`), read by Home, the Health card, `orch counts`, `orch status` and the watchdog. An add-on's
  `[[watch]]` check with `status = true` gives `orch status` its line, so the core names no add-on (R1.2). The
  watchdog starts nobody for a line that only waits for a usage limit or a busy computer; Home still says it.
- 2026-12-22 (ORCH-4904, owner pick B on q1, `security`): **orch does not ask its own repeat questions.** A security
  review with a problem makes no card: the release waits (as before) and one line under Answered names the pull request
  and the finding, with Release anyway; only a person's click on it lets the release go. A Usage rule the person said is
  applied at once by `orch usage propose`, with one line and Undo (2 days, while nobody changed the rule since). This
  replaces "a rule said becomes a card the person applies" (ORCH-3037). Accepted: a helper names the person's words
  itself; every change is in the Usage history with those words.
- 2026-12-22 (ORCH-3386, relay partners step 4): **a link between two workspaces is live only while both admins have
  it on, per direction, and passes plain texts only.** Workspaces keep their real ids across relays, so a message
  travels byte for byte and no message format changes (this replaces the stand-in ids and the `fed` field
  of the 9 Dec plan). Each relay decides with its own row; the partner's workspace key is pinned on the link and
  vouched for by the partner's relay only. What our ticket is about (title, ticket line) never goes to a partner. A
  text that ends undelivered is told to its sender. Contract `contracts/relay-partners.md` section 10.
- 2026-12-22 (ORCH-4711, owner picked the full version on q1): **a workspace that asks gets the result by itself.** A
  ticket made from another workspace's plain message, Inbox file or Chat request sends its summary and files back at
  Review, answering that message; before, only a handed-over task did. Files go out with no extra question (the owner
  accepted that). Only a ticket made FROM the message, never one it was put on later, and only to a workspace of our
  own relay: another company is answered by hand (ORCH-3386). The sender sees Delivered, In their Inbox, On their
  ticket, Answered on its own ticket.
- 2026-12-22 (ORCH-4720, owner pick S, the small version): **thanks and repeated pings start no helper.** A text from
  another workspace that says thank you and nothing else (fixed phrases, `orch/thanks.py`, no model) is one line on the
  ticket it answers: no new ticket, no question, no helper, a finished ticket stays finished. One other word, a question
  mark, or an open question of ours it may answer, and it goes to a helper as before. Calls of one webhook for one ticket
  are grouped: the first starts a helper at once, more within 10 minutes wait in the inbox and go together, the same call
  is written once. A file sent up to 2 minutes before its text goes on that text's ticket. Not built (the full version):
  a "for information" mark and a warning at five runs a day.
- 2026-12-18 (ORCH-4531, owner on q2 and q3): **helpers get one real browser per workspace, with full access.** One
  Chromium that keeps its logins, one profile per workspace, a VNC view in the dashboard; only the cloud metadata
  address stays blocked, local addresses open. On a Mac its window starts minimised. Helpers never get its debugging
  port: orch's own door shows each one its own ticket's tabs. The walled browser per ticket stays as the later locked mode.
- 2026-12-22 (ORCH-4737, owner): a person can choose up to **20** helpers (before: 10) for Helpers at once
  (`workspace.live_max`) and Helpers working at once (`workspace.auto_max`). The defaults stay (no limit; 3), and only a
  person raises them.
- 2026-12-22 (ORCH-4716, owner pick F on q1): **the small model first.** Every ticket starts on Sonnet and no word in
  its text picks the model. orch picks Opus itself only for a fact of the plan: the kind of work is a draft or
  design, the ticket holds several tickets, or 8 or more tasks are open. The helper judges the rest (security, a hard
  design, several parts) from its own plan and moves the ticket up; two failures move it up as before. Chat's Auto
  keeps its words (one message, no plan). This replaces "when unsure: Opus" of ORCH-252.
- 2026-12-22 (ORCH-4914, owner pick A on q1): **one word and one place for where a subscription stops.** A percent of a
  subscription is a stop ("stops at 90%", "no stop"), dollars of an API credit stay a limit. The stop is set in Change
  rules on the Usage page; Settings, Your helper only links there. "How work is spread" is not shown until helper
  starts use it. The command keeps its name (`orch usage limit`).
- 2026-12-22 (ORCH-4499, owner pick A on q1): **outside Inbox items get a proposed ticket; only a clear booking code
  goes by itself.** A mail, webhook or tool item may be proposed any open ticket. With sorting on for its source, it
  goes there by itself only when a clear code (6 or more capital letters and digits, really mixed) stands on exactly
  one open ticket: a note, never a start. A ticket key, a plain number and the model's guess stay proposals at any
  level, because a sender can be faked. This replaces "mail gets no guess" and "only linked tickets" of ORCH-4006.
- 2026-12-22 (ORCH-4547, the owner on q1): **a person turns sorting on for any source at once.** The lock of about 30
  decided proposals per source (ORCH-3997 challenge) is gone from Settings > Inbox and `orch inbox sort`; "You
  accepted 41 of 44 proposals" stays as information. Off stays the default and only a person turns a source on. A
  source from outside says once, when it is turned on, that a sender can be faked and a helper may read the note.
  Mail and website forms have no sureness level: only a clear booking code goes by itself (pick A on ORCH-4499).
- 2026-12-22 (ORCH-4787, owner: what the Manager does by hand becomes a fix in orch): **a free helper place is
  filled within a minute.** The automation add-on's pass (every minute, no AI call) also moves the line for a free
  place, not only a full `orch run tend`. While others wait in line, the session of a finished ticket ends after 2
  quiet minutes. A helper that only waits for GitHub, the merge queue or a review does not count in
  `workspace.auto_max`. The load hold ends when the 1-minute load is back under the limit, and Monitor's overload
  rule clears at 0.8 per core instead of 0.5. A start on a closed ticket is refused in plain words, never put in line.
- 2026-12-22 (ORCH-4795, owner pick A on ORCH-4746): **Insights is the Work tab of Usage.** Usage has two tabs: Accounts
  (opens first) and Work, read only when it is opened. The health check is on Skills; recording, sharing and deleting a
  ticket's details are in Settings, This workspace, and belong to orch itself (the `insights.*` settings keep their names
  and values). Insights ends as an add-on. A workspace that had only Insights gets one row on Home; orch never turns
  Usage on by itself.
- 2026-12-22 (ORCH-4652, part of ORCH-4528, owner): **the dispatcher may fill Ready from Backlog, off by default.** With
  `workflow.ready_low` set (0 = off) and fewer tickets than that ready to start, one pass moves up to
  `workflow.ready_fill` (default 8) from Backlog to Ready. It skips a person's ticket, titles that start with later,
  draft, plan, experiment or feature wish, sub-tickets of a plan that waits for a yes, Factory runs and work from
  outside (another workspace, a mail, a call, a webhook, a tool), and moves a ticket only once, so a person moving it back wins. Without the setting ORCH-2502
  holds as before: nothing in Backlog starts by itself.
- 2026-12-22 (ORCH-4618, owner pick C on ORCH-4617): **a helper never gets an MCP server or its sign-in, only orch's own
  door.** One local address per server for each run; orch starts programs, signs in, renews, blocks tools and logs calls
  in one place, so a new helper tool needs only "point at an address" and no per-tool block or key options.
  Known limit: a helper runs as the same user, so it could swap the files of a local server program and get that one
  program's key.
- 2026-12-22 (ORCH-4929, owner yes on q1): **one state to decide from.** Whether a helper may start is decided in
  `runs_live.may_start` alone, with one rule for a busy computer (1-minute load per core: orch's own starts wait above
  1.25, everybody's above 2.5 as before). The 5-minute rule of ORCH-2502 is gone, and `workspace.background_load` is only
  about background tasks. A one-step start waits for the same reasons as a live one. Why a pull request waits in the
  merge queue is said by one function, tries are counted in `queue.json` alone, and red groups survive a restart.
- 2026-12-22 (ORCH-4807, owner: what the Manager does by hand becomes a fix in orch): **a start that an add-on holds
  waits in line.** When Monitor or Usage says wait, `orch run start` keeps the start with its priority, tool and words
  in the one line for a free helper place, as a full house does, also for a ticket in Backlog. Before, the start was
  refused and forgotten. The ticket still says why it waits; a person's own start still goes ahead.
- 2026-12-23 (ORCH-4623 q1, owner picked A): **the relay may hold one team sign-in for a shared MCP server.** The relay
  admin signs in with a team account and ticks tools and workspaces; no workspace gets the sign-in. No per-person sign-in
  on the relay. Nothing of it goes on the production relay without the owner's OK. Contract `contracts/mcp-shared.md`.
- 2026-12-23 (ORCH-5304, owner's answer): **an add-on made in the workspace is the owner's to turn on with any sign-in
  of theirs** (sign-in link, own password, relay), as a "!" line already is (ORCH-4350). An add-on from a git link stays
  the sign-in link's alone. Before, both were, so the owner signed in by relay had no way to say yes again.
- 2026-12-23 (ORCH-5175, security review s4, R3.2): **with Backup to another computer on, only a wait set on this
  computer starts a helper by itself.** A wait on a pull request, a ticket or a time, and a 'Try again' answer, that
  arrived or changed through sync start nothing here: the ticket says so once and a person goes on with
  `orch run start` (or sets the wait here again). Core records the waits it set in its local store
  (`history.wait_here`, contracts/history.md). Without sync nothing changes. Left open: the words of a ticket that
  waits here can still be changed by the other computer.
- 2026-12-23 (ORCH-5298, second look r41, R3.2): **the same for every other start orch makes by itself.** With
  Backup to another computer on, the dispatcher starts only a ticket this computer made or set to Ready
  (`history.status_here`), the automation add-on acts only on a failure question asked here (`history.asked_here`),
  and a ticket that waits for the helper's sign-in goes on only when that wait was set here. A ticket that arrived
  or was moved through sync waits for a person (`orch run start`, or its status set here again).
- 2026-12-24 (ORCH-5391): **a workspace that had Backup to another computer on before that update keeps its own Ready
  and waiting tickets.** Their status or wait counts as set here when the history line that set it is recorded as made
  here; one that came through sync stays held (contracts/history.md).
- 2026-12-24 (ORCH-5761, focus F4): **a switch that is on works without a repeat made by hand.** While "Start tickets
  by themselves" is on, the automation add-on's minute pass has core start the helper watcher's pass (every 5 minutes,
  within a minute for a new ticket); while the Reviewer is on, its pass every 15 minutes. Same limits, same pause, one
  of each at a time. A workspace whose script repeats run `orch run tend` or `orch review tend` keeps them: orch
  stands back until the repeat is paused or gone. Without automation the switches say that nothing starts, with the
  button that ends it. The defaults stay off. ORCH-4699 moves both to the Manager later.
- 2026-12-24 (ORCH-5124, owner): **a chat between two workspaces stays a chat, for everyone.** A line a person
  types in Chat to another workspace for no ticket is a chat line there (no ticket, no card, no helper; Move makes
  a ticket), or the answer to the one ticket that waits for it; an answer never makes a ticket. A helper's text, a
  file and a handed-over task stay requests with their card. No switch (`docs/relay.md`).
- 2026-12-27 (ORCH-6430, owner): **only a pure hello stays in Chat.** A greeting and nothing else never lands on
  the ticket that waits for that workspace; every other line goes as before. A program decides, no model.
- 2026-12-25 (ORCH-4698, concept ORCH-4685): **the seven parts of the owner's script are tasks of the Manager, and
  none is built or run twice.** Account question, hung git, To do runs low, the watchdog, and from add-ons
  (`[[manager_task]]`) the Health card, the daily summary and the account order. Each has its own level. A job that had
  a switch keeps it: that switch on is Alone, wherever it is set. The account question and the hung git had none and
  start on Alone, as today. On Off, Tells me and Asks first the part leaves the job. With the Manager off nothing
  changes. These jobs use no AI, and an AI run cannot hand them in. While the Manager is on, the watchdog's helper
  starts by itself only with room under its limit a day (0: only the ticket opens); a person's yes starts it.
- 2026-12-26 (ORCH-4695, manager, technical, after an outside security review): **the Manager never has more than a
  person gave it by command.** On, its limit, the levels, the always-asks list and `workflow.watchdog` are kept a
  second time in the orch home (as the permission mode is); the settings file can only make them stricter. An older
  switch gives Alone for its own job only. A start holds its room under the day's limit in one step, a yes too; with
  no limit set a yes is enough. Off, pause or a lower level takes its starts out of the line.
- 2026-12-26 (ORCH-4699, technical): **the helper watcher and the Reviewer are tasks of the Manager, and orch still runs
  them itself.** Their task is the same switch as in Settings, so there is one runner and nothing is switched over by an
  update. They go on while the Manager is off, with the rights and times they had. Off there holds a repeat's pass too
  and stays off on this computer until a person turns it on. A switch that only came with files is never turned on
  unseen. The release keeper stays a repeat: two runners could release twice, so its row only shows it.
- 2026-12-25 (ORCH-4829, owner pick A; ORCH-5930 to ORCH-5933): **orch paces its own work.** Four limits, each
  changeable and only a person widens them: 8 findings per job in a day, no new finding while more than 50 are
  unstarted, 30 cards on Review, and with more than 30 pull requests in the merge queue no build starts by itself
  (reviews, cause-finding, begun work and a person's starts go on). `orch usage pace` shows the pace of each
  subscription with that queue beside it; while behind pace, helper starts take turns on the subscriptions, only with
  all four limits on.
- 2026-12-25 (ORCH-5924, owner, picks of ORCH-5778): **every picture of a ticket opens on the phone when its name is
  tapped.** The phone asks for that one file (`load_file` beside `load`), the computer sends it then and not before; no
  extra message, no notification. A file the check finds a password in stays on the computer and says so.
- 2026-12-25 (ORCH-5925, owner, same picks): **PDF, video, sound, Office and zip files of a ticket reach the person's own
  signed-in phones,** although their inside cannot be checked for passwords (the readable part is, and the file must be
  what its name says). Never on a page for a group, another workspace or a subscriber. Over 4 MB only on a tap.
- 2026-12-25 (ORCH-5926, owner, same picks): **web links open over the chat inside the app;** Done returns to the same
  line, Safari stays one tap away.
- 2026-12-25 (ORCH-5922, owner pick A on card 2 of ORCH-5778): **the phone's first place is Needs you.** The bottom
  bar is Needs you, Workspaces, Inbox (Tickets joined it with ORCH-5923). It lists every workspace's questions, then results to check, and questions are
  answered on the card. It replaces the Start tab (ORCH-3542 D1: pins and dashboard are a row on the workspace's
  screen; the phone no longer hides workspaces) and the filters of a long Workspaces list (ORCH-3434 B).
- 2026-12-25 (ORCH-4228, owner pick A of three drafts): **Spaces on the phone sit inside their workspace.** The open
  Spaces are the first group on a workspace's screen; one opens with Chat (its lead helper's one chat) and Needs you
  (the open questions of its tickets) side by side. Only name, icon, goal, end date, counts and chat lines reach the
  phone, never to-dos, notes or files, and only while the relay is turned on (`docs/spaces.md`, `relay-api.md`).
- 2026-12-25 (ORCH-5921, owner): **the phone rings only for what needs the person, and for tickets they wrote in or
  started on the phone.** Those stay unread until seen; news end when the ticket is done and seen, 7 days after the last
  own line, or with one tap. Opening a ticket turns nothing on. Another finished ticket waits silently in the list.
- 2026-12-26 (ORCH-6215, owner): **a swipe to the left on a workspace offers Read all and Hide on this phone.** Hide is
  this phone's own choice: the workspace is gone from its lists, Needs you, Tickets, search, counts and notifications,
  and only the person brings it back, from a line at the end of the list. No other device hears of it. It takes the place
  of "the phone no longer hides workspaces" (ORCH-5922); the person-wide Hidden (ORCH-4525) stays as it is. Read all
  tells the person's other devices once its Undo is over. The web app has the same two in the `⋯` of a chat row.
- 2026-12-26 (ORCH-6216, owner): **the phone's one chat with a workspace's helper is General chat, and it is always
  there.** It stands first in its workspace and is never archived or deleted; "Archive old chats automatically" moves only
  its messages older than the setting to Older messages, never an open question, an unsent text or something unread.
  "Always on" means a text starts the helper at once, not that a helper runs while nobody writes.
- 2026-12-26 (ORCH-6217, owner): **Tickets on the phone stands by day, and a round New ticket button is at the thumb.**
  The new chat opens in the Tickets tab, where it was started.
- 2026-12-27 (ORCH-6254, owner approved build step 2 of ORCH-6226): **a phone's share onto a ticket starts its helper
  as a text does; a handed-over task asks the same card as a request; a talk between two workspaces that went on by
  itself more than twice waits for a person.**
- 2026-12-26 (ORCH-6261, owner picked draft A on ORCH-6257): **a request from another workspace is Do it, Answer
  only or Decline.** An answer leaves only after the person's Send, and orch refuses a helper's own send for such a
  request. Decline sends "Not taken on" and replaces Discard on this card. The sender cannot mark, preselect or
  change anything on the card. The asking ticket shows where the request stands (`docs/relay.md`, "The request
  card").
- 2026-12-26 (ORCH-6262, owner picked draft A on ORCH-6257; replaces "Always start theirs" on the card of ORCH-4702):
  **whether a workspace's requests start by themselves is set in Settings > Relay, never on a card.** One row per
  workspace: Ask me first or Start by themselves, by a signed-in person's click; older standing allows for tasks count
  and show there. A ticket the rule started says so. The card opens the sender's whole message as plain text.
- 2026-12-26 (ORCH-6227, owner picked draft D4): **a ticket can be pinned** when it is made or opened, to follow it. Home
  shows only what is new on pinned tickets; the tab Pinned of Tickets keeps all of them, also closed ones with what came
  out, until they are unpinned. A pin never changes how a ticket runs or "I review the result".
- 2026-12-18 (ORCH-4531 q2, owner; built as ORCH-4538): **the browser has full access by default, and locked mode is a
  switch per workspace.** On gives each ticket a fresh browser that only reads listed sites and turns the shared one off,
  with its logins kept. Only a person switches it.
- 2026-12-27 (ORCH-6352, owner): **what the person marked as read leaves Needs you, unanswered.** Read all on a workspace
  and Mark as read on a ticket take its entries off the list and out of the red number, on this phone or in this browser
  only. The question stays open everywhere; a new or changed one comes back. Only opening a ticket takes nothing away.
- 2026-12-27 (ORCH-6421, owner approved draft R on ORCH-6356): **a new ticket needs only the person's words; orch chooses
  the rest and starts by itself.** orch writes title and tasks, chooses what fits (add-ons bring their own offers),
  shows it and starts after 10 seconds. The person only takes out or adds. Nothing goes to other people before their yes.
- 2026-12-28 (ORCH-6585, owner's yes on the list proposals-1-jan): **an answer on the ticket page waits 5 seconds with
  Undo, as on Home**; no plain question sends at once there any more. Pulse takes who is working, idle or waiting from
  the same record as Live, never from the age of the last line.
- 2026-12-30 (ORCH-6743, owner): **the Chat on a ticket shows keys, tokens and whole links as the helper wrote them**, no more [hidden] (replaces ORCH-2352). What leaves the computer by relay, sync or publish is checked as before.
- 2026-12-30 (ORCH-6770, manager): **a Merge click never throws away a merge queue group that is being checked.** When both
  change the same files, the queue takes the click and merges that pull request right after the group; the ticket says
  so. Any other click merges at once, as before. What is merged was still checked together.
- 2026-12-31 (ORCH-6863, asked by Management, owner's answers on the ticket): **slow a heavy program down before
  stopping it, and let a workspace's helpers give way.** Monitor's `lower` uses the macOS background band, the only
  priority a normal user can give back from outside; Linux and Windows keep tell, suggest and stop. The undo never
  follows the rule's own number. `workspace.helpers_priority = low` (off by default, only a person) starts helper runs
  through the macOS utility clamp or Linux nice 10, never the band (ORCH-3615). One switch, not three levels.
- 2026-12-31 (ORCH-6884, owner picked "own folder" on ORCH-6880): **a space has one normal folder, `spaces/<name>/`, with
  its rules, skills and docs.** orch hands it to that space's helpers in the start text and links nothing into a tool's
  skill folder; it uses only a folder it made and remembered. The space's rules win over the workspace's, never give a
  permission; a workspace skill wins a name clash. It sorts, it does not lock.
- 2027-01-01 (ORCH-6954, owner): **with a relay, people and phones are managed on the relay.** The relay tells each
  workspace whose phone it is; nothing is tied in the workspace, and the phone's answers carry the same identity as a
  dashboard sign-in through the relay. The phone app can sign in with the relay account. A workspace without a relay
  has its owner.
- 2026-12-31 (ORCH-6634, owner's yes on the list proposals-1-jan, points 28, 29, 31, 32, 35): **workspaces that work
  together.** The admin's link is the trust basis for a group's writer too: its first line is let in like a direct first
  message (RP3 A), only when the guarded copy of the list says this workspace takes its texts and has that key. Messages
  that waited while the workspace was linked again go out under the new link, sealed again only if our own key sealed them.
  A ticket that waits on a removed workspace asks its person at once. A new device reads the questions still open. An
  invited workspace sees its own group lines as "You".
- 2027-01-02 (ORCH-7005, owner picked A on ORCH-6995, replaces the VNC view of 18 December): **one live view on every
  system.** The browser sends its own pictures on Linux as on a Mac; the view shows the web page without the browser's
  frame, and no screen program (x11vnc) or noVNC is needed. Linux keeps its own screen (Xvfb).
- **1 Jan 2027, ORCH-6954: a workspace has only its owner.** Owner's pick: extra people in a workspace are removed
  completely (`orch people on/add/rename/rights/remove/tie`, password invites). People, their rights and their phones are
  managed on the relay only; the workspace takes the person from the relay's answer. What stays local is cutting off a lost
  phone and letting it in again. People of an old file keep their name in the history and get no access.
- **1 Jan 2027, ORCH-6954: a phone is added only through sign-in.** Owner's pick: the QR code, the phone code and the
  invitation link are removed from the relay, its admin page and the app. The old addresses answer `410` with what to do.
  Phones that are connected stay connected. Another workspace on a phone: the admin gives the person a right on it.
- 2027-01-02 (ORCH-7015, owner): **one terminal per command.** Run in terminal on a card, and Run here in a chat, open a
  terminal of their own that closes when the command ends; the person's plain terminal is never used for them. A run card
  may also be answered by the person's own word (I ran it, It worked anyway), saved as such; a helper never answers one.
- 2027-01-02 (ORCH-7021, owner: build all three): **nothing waits that need not wait.** A new ticket starts as soon as orch
  set it up, with no countdown (replaces "starts after 10 seconds" of ORCH-6421), also with the page closed. With no plan it
  starts too, and its helper plans from the person's words. Wait, an open change and an unclear wish still hold it. In Chat
  on the computer the helper's lines show while it writes them; the saved message stays the record.
