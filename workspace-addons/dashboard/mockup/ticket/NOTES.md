- Kept A review; added the summary, compact file actions, bounded preview, expanded requirement, and next-step explanation. Carried headers and file actions through the other states.
- Shared snapshot: 3 need you; Anna and Ben own tickets; Helper is the helper. Newsletter 23 min; survey 12:26; sign 12:32; typo 12:27; question 27 min.
- Motion: retain entry, progress and status transitions; honor reduced motion. Preview stays collapsed until requested.
- Performance target: no new dependencies or external network requests; interactions below 100 ms and animation frames below 16.7 ms. Loading and empty states remain available through the Preview pill.


## Revised after the owner's comment (13 Nov)

The tabs are directly below the ticket header; open Tasks to see each task’s evidence, Files to see its attached files, and Activity to see what happened.

### ticket-review.html

- Expand and every file preview now open the same file viewer with the survey title, details, Open in new tab, Download and Copy link.
- × Close, Esc and clicking outside close the viewer and return focus to the opening control.
- ORCH-1874: when the file in the project differs from the copy a step saved, the result row says "Changed since this step." with "See the current file" (the file as it is now). Shown here on the survey row as that state.
- Added counted Tasks, Files and Activity tabs; the survey note belongs to reading the answers and the summary file belongs to writing the summary.

### ticket-working.html

- Kept the compact Progress overview and added working Overview, Tasks, Files and Activity tabs below the header.
- Each task opens its own notes, files and links; the skipped photos and unfinished test mail explain why there is no evidence yet.
- The newsletter plan identifies its two related tasks and opens in the closable viewer; Files also links to the full grid.

### ticket-change.html

- Added tabs with task and activity counts while keeping the Overview.
- The price list is linked to comparing prices and updating the sheet; the shipping-cost request clearly has no result yet.
- Price-list previews use the same closable viewer and file actions.

### ticket-question.html

- Added Overview, Tasks, Files and Activity tabs below the header.
- Tasks and Files show honest zero counts and explain where future evidence will appear; Activity shows the supplier question.

### ticket-copy.html

- Added working tabs and retained the current Overview.
- The printing task opens its completion note; Files explains that no file is attached and links to the full grid.

### ticket-done.html

- Added working tabs and retained the result and compact Progress overview.
- The opening-time task opens its completion note; Files shows zero attached files rather than counting the note as a file.

### opus-ticket-review.html

- Added the same counted tabs with task evidence and file ownership labels.
- Replaced placeholder preview and download links with the actual survey file; the preview has × Close, Esc, outside-click closing and focus return.
- Kept the shared shell and Preview pill, and repaired the embedded survey preview.

Validation: browser checks passed for all seven pages in loaded, empty and loading states, with no page errors. Checked task disclosures, tabs, file opening, Close, Esc, outside-click closing and focus return. Existing motion and reduced-motion settings remain; the new viewer and evidence use brief transitions.


## Revised after the owner's comment (13 Nov)

### opus-ticket-review.html

- Made review checks, history and actions visible, renamed the Properties heading, and gave the title a full row so the actions cannot squeeze it.
- Tasks use separate title and note lines and Done, Skipped or Working labels; task evidence can still be opened.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### ticket-change.html

- Made the short notes, ticket actions and property fields visible without Details or More disclosures; separated the owner control from its label.
- Tasks use separate title and note lines and Done, Skipped or Working labels; task evidence can still be opened.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### ticket-copy.html

- Made the short notes, ticket actions and property fields visible without Details or More disclosures; separated the owner control from its label.
- Tasks use separate title and note lines and Done, Skipped or Working labels; task evidence can still be opened.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### ticket-done.html

- Made the short notes, ticket actions and property fields visible without Details or More disclosures; separated the owner control from its label.
- Tasks use separate title and note lines and Done, Skipped or Working labels; task evidence can still be opened.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### ticket-question.html

- Made the short notes, ticket actions and property fields visible without Details or More disclosures; separated the owner control from its label.
- Tasks use separate title and note lines and Done, Skipped or Working labels; task evidence can still be opened.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### ticket-review.html

- Made the short notes, ticket actions and property fields visible without Details or More disclosures; separated the owner control from its label.
- Tasks use separate title and note lines and Done, Skipped or Working labels; task evidence can still be opened.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### ticket-working.html

- Separated task titles from notes, showed the skipped-photo reason on its own line, and included the current test-mail task in the Tasks tab.
- Tasks use separate title and note lines and Done, Skipped or Working labels; task evidence can still be opened.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### assets/survey-results.html

- Checked the standalone survey result at 1280 × 800; its title, findings and answer count remain readable.
- Kept the real 112-answer survey content and the file used by ticket previews.

Validation: all 39 main pages passed loaded, loading and empty checks at 1280 × 800. Task status words, title and note spacing, owner changes and Undo, file upload and keyboard focus, and Focus headers and earlier-task lists passed browser checks.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### ticket-change.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### ticket-copy.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### ticket-done.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### ticket-question.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Questions now share recommended choices, a checked written answer, an answered state and Undo; phone and desktop show the same reply.

### ticket-review.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### ticket-working.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.

## Owner feedback 14 Nov (lane owner-fb-v2)
The current ticket header is the strip in `../sweep/d-ticket-states.html` (all five states) and `../proposals/f-ticket-check.html` (Check: Looks good / Send back, Result, What the helper did). The product matches them; the older pages here keep their 13 Nov look until they are replaced.

## Working ticket header (ORCH-70, 17 Nov 2026)
Owner accepted on 16 Nov (ORCH-64 card): while a helper works the header has no box, one line above the title (ticket
number, state, helper, minutes), one Watch live, and Stop plus the two terminal commands in the ⋯ menu. No helper bar,
no Live session card, no empty Owner row; the top bar shows only "Tickets › ORCH-n". Pages: `ticket-working.html`,
the Working strip in `../sweep/d-ticket-states.html`; master: `.strip-plain`, `.strip-kicker` in widgets.css.

## Review stack (15 Nov 2026)

### ticket-answers.html

- A question the helper took back (`orch ask T --take-back q4 "why"`) stays in this list greyed: "Taken back: <reason>", no card, gone from Needs you and Review (16 Nov).
- No Decisions tab (owner 15 Nov): the card answers sit under the ticket's questions ("Earlier answers"): "What applies now" first, then one record per answer, newest first (kit `UI.appliesNow` / `UI.answerRecord`).

## Report a problem (diagnostics D3, 15 Nov)
`ticket-report.html` (`?s=page|form|busy|done|copied`): the "Report a problem" button in the top bar and its dialog (what happened, what you expected, a picture of the page, ticket text and helper conversation, Create report, Report ready with the checks, a line to paste, Ask a helper to investigate, Open folder). The button is in the top bar of every page; on a ticket page and in an add-on frame the dialog names that ticket or add-on. The form also takes "Anything else?", added pictures and files (pick, drop or paste, up to 10) and, only when the workspace is connected to a relay, the tick box "Send this report to the admin of <relay>"; Report ready then says "Sent to the admin of <relay>" (or "Not sent: <why>" with Try again; the report stays on this computer). Pictures (ORCH-3013): under the picker a line always says that orch cannot read what a picture shows; when the report is sent and a picture was added, an unticked box "Send the added pictures too: I checked that no password or key is visible in them" appears, and without that tick the report goes without the pictures ("Without the added picture: it stayed on this computer." on Report ready). The same box appears for any added file orch cannot read as plain text, decided by the file's bytes as the server decides (a Windows log in UTF-16 or Windows-1252, a PDF), and the words then say "files" or "pictures and files" instead of "pictures" ("Without the added file: it stayed on this computer."; ORCH-5600). The relay admin page that lists them (also called Report a problem) has no mockup: the relay admin portal is not part of this mockup set. The product's picture of the page is a snapshot of the page text with every typed value masked (no screenshot library).

A feature wish (ORCH-81, owner pick A, 16 Nov; `&about=feature`): the button keeps "Report a problem"; the dialog starts with a switch "A problem" / "A feature wish". For a wish the words become "What do you want?" / "Why would it help?", the page picture and ticket text rows are hidden (off), and Report ready says "Your feature wish is saved in this workspace." with only Close: a wish is sorted first, never handed to a helper from here. The relay admin page marks a shared wish with a "Feature wish" chip.

- Properties: **Model** (ORCH-49). orch picks Sonnet or Opus before each start (shown as "Let orch decide (Opus)", the reason in the tooltip); a person picks Haiku, Sonnet, Opus or Fable, or hands it back. A running helper switches when its turn ends, else it applies from the next start. Haiku (fastest) and Fable (drafts) are only ever a person's choice (owner 17 Nov, ORCH-257); a ticket on Fable ends with one card of three or more drafts side by side. Shown in `ticket-working.html`.
- A question with a card (16 Nov, ORCH-65; `ticket-question.html#card-question`): the question text and the card's pictures together (Today first on a choice, the suggested option marked), "Look and answer" opens Review at that card; the top line names the agent that asked ("Manager asks: …", the agent's own name), "Helper" only when none is known.
- An ideas question (22 Dec, ORCH-4884; `ticket-question.html#ideas-question`): the question lists its ideas, one row each, and "Look and answer" opens its Review card, where they are sorted (Keep / Later / No).

## Released or only merged (ORCH-87, 17 Nov)

### ticket-done.html

- A finished ticket with a merged pull request shows one line at the top: "In release 30 (installed here)" (green ✓),
  "In release 31, not installed here yet" (amber !) or "Merged, not released yet" (grey –). orch works it out from the
  merge commit and the installed release; no line when it cannot tell.

## ORCH-185: what you asked, due day, activity (17 Nov)

- What you asked: pictures and files the person attached when making the ticket are listed there (with a thumbnail), not under Result. A one-sentence wish stays in the note.
- Due shows the day ("Fri 20 Nov", the year only when it is not this year), never a bare "Fri".
- Activity: a note edit keeps its own row with "Was: … → Now: …" (at most 200 characters each).
- Picture viewer (kit): a picture gets the tall window and a smaller header at 700 px and wider, so a 640 × 480 picture is shown whole.
- `ticket-working.html` shows the attached picture (thumbnail, "attached by you") under What you asked and an Activity row with Was/Now. The picture viewer says "Attached by you" for such a file.

## Add to this ticket (ORCH-238, 17 Nov)
`ticket-working.html` shows the card at the top of the story: the helper's live screen (kit `.session-dock.in-card`,
read only) above the shared composer (`kit/composer.js`). A person writes what is new, pastes screenshots or adds
files; one click puts the files on the ticket and tells the helper (starts one when none runs; Send back in Review).
It is the ticket page's own box, separate from Focus (owner answer on ORCH-238).
## ORCH-240 (17 Nov, owner's words)

- The tab and card are "Tasks"; sub-tickets of a plain ticket are headed "Sub-tickets"; epic sub-tickets show
  their ticket number.
- Overview lists files by their real name with extension, newest first like the Files tab.
- Activity names the task (never "c1") and shows "Was: … → Now: …" for title, owner, due and task renames.
- Owner box suggests the workspace's people and warns on a new name; a past due day shows a hint;
  "Due Mon 16 Nov, 18:30" within a week.

## ORCH-235 (17 Nov): one word per ticket state

### ticket-waiting.html

- A ticket that waits for a date or the outside says Waiting (never Needs you), with its date and what it waits for:
  "Waits until Mon 09:00 · The price list from the supplier". Needs you stays for a helper's open question.
- The product's ⋯ menu offers every board lane except Needs you (Backlog, To do, Working, Waiting, Check, Done,
  Won't do, Superseded); Waiting asks for the date and, optionally, what it waits for.
- Check after a move by a person reads "Moved to Check by Anna 14:23", never "Helper finished".
- An epic whose sub-tickets are all done says so and offers Mark Done; Done with open sub-tickets asks first
  ("Mark Done anyway" or Cancel).

## Prepare on a saved ticket (ORCH-742, look B picked by the owner 19 Nov)

Saved from the real ticket page (draft ORCH-730 section 6, draft folder draft-742 removed):

- `ticket-preparing.html`: the sentence under the title says "Preparing: reading the links and filling in the ticket."
  with a small spinner; Start stays, no live Working header.
- `ticket-prepared.html`: "☰ Prepared today 09:41. Press Start helper to begin." (the sentence names the button: Start helper, or Continue after an earlier session, ORCH-1696). (hover: described by the helper, not checked).
  Under What was asked, What I found is one line ("2 sources read", "! 1 could not be opened"); a click opens the key
  facts and the sources with Open ↗. The sources it could not open stay in sight in the same box, each with Attach it
  (moves to Add to this ticket).
- `ticket-not-prepared.html`: "Not prepared yet. Start still works." In line: "In line to be prepared. Start still works."
  While Start is greyed (the helper is not signed in, its reason and Sign in stand under it) no line says to press it
  (ORCH-4992): "Not prepared yet.", "In line to be prepared.", and for a ticket never started "No helper has worked on it yet."
  Helper signed out (ORCH-3774): Save starts nothing and the line is the core's "Waits for the sign-in: Codex is not
  signed in yet." (state word Backlog); an answer starts nothing either and the ticket is Waiting with the same line
  on its page, in the list and in the CLI.
- Phone (no static mockup; Simulator `-relayMode mock -seedPaired YES -mockPrepare YES -openChat ws_pilatus001
  -openTicket t_prepspring` or `t_prepsurvey`): Preparing / ☰ Prepared under the title, a What I found row above the
  steps row that opens a sheet with the facts, the sources and Could not open.

## Role page (ORCH-827)
`ticket-role.html`: a ticket that runs by itself, as the owner picked draft A2 on ORCH-812. Header chip "Runs by
itself", Start now (ORCH-6418, before: Run now) and Pause (Turn on while paused); tabs Overview · Runs · Repeats · Chat · Files. States by the
preview controls (`?state=running|question|paused`), tabs by `?tab=role-runs|role-schedule|role-chat|role-files`.
About this role shows the same totals as the Automation page block "What the roles found": runs, findings, their
tickets fixed / open / dropped, files nobody opened (unknown where nothing was measured). The look is in the master
(`widgets.css`, "Role page"). Demo data is invented.
`?state=stopped` (ORCH-5369): the repeat is on but Automation is stopped. The page promises no next run then: the
header says "Automation is stopped", Next run and Next runs read "None while Automation is stopped", each with
Start Automation. A failed script run reads "the script failed" with a button "What it printed"; a repeat of
scripts only has no Helper strength and no Time limit row.

A repeat held by its open question (ORCH-6729) follows the same rule without a page of its own: Next run and Next runs
read "After your answer", the last run says "It tries again after your answer." The question card holds the one Answer.

`?state=held` (ORCH-5369): the whole workspace is paused (`orch pause`). Same places, "Automation is paused", each
with **Turn on Automation** (the Turn on of the paused line on Review).

## ORCH-415: one status, one ask heading, starts never filled (18 Nov)

- `ticket-idle.html` (new): a ticket In progress with no helper. The pill says **In progress** (Working is said only
  while a helper runs), the line under the title says "No helper is working on it right now.", as the Add to this
  ticket box below does.
- ORCH-1850: right under the header, the handover row answers "where did it stop": **Last marked step · <task>**, then
  who marked it and when, and what the run record says ("Claude last worked 1 h ago", "The last run ended without
  finishing", or "No helper run on record"; the helper is named only from a real run or session). One click, See in
  Activity, opens the event. The marked task reads **In progress** (◐), never Working: Working is said only while a
  helper runs. The task done last keeps its evidence line, and Progress comes before Results while the ticket is open.
- The start is outlined, never filled (UX D2): its cost in one line above it ("On Opus · estimate about $1.20, $0.40
  used so far") and, on a strong model, the same start on Sonnet beside it (kit `.cost-pick`). Every page's
  Start helper is outlined too.
- `ticket-working.html`: one **What was asked** section holds the description, the person's note and the files they
  added (it was "What was asked" plus "What you asked").
- Changes to add, empty copy (ORCH-1809): a copy that brings 0 commits and 0 files shows one quiet `.meta` line
  ("The copy has no changes to add. Nothing to apply.") instead of the card, with no Apply changes; Home says "No
  changes to apply" and links to the ticket.
- Header in every state (ORCH-2089): the product now draws the unboxed strip of `ticket-idle.html` /
  `ticket-working.html` when no helper runs too: one line "KEY · kind · status pill" above the 28 px title (24 px on a
  phone), the sentence and facts below. A Done ticket whose only result is its completion note shows "Results · 1 note"
  without the "Nothing yet" line, as `ticket-done.html` draws it. No mockup change was needed.

## ORCH-2140: what the owner accepted from the workflow drafts (25 Nov)

- ticket-start.html?start=notool (W2): a saved ticket with no helper tool set up shows "Two ways to start" (Set up a
  helper, or paste "Work on orch ticket ORCH-12" into the AI tool you already use) instead of a Start that cannot work.
- ticket-question.html (W3): the header says only "Waiting for your answer since 12:26."; the question shows once, in
  its card, with what happens after the answer under it. No second Answer button in the header.
- ticket-question.html (ORCH-2388): the choices of a question are the answer tiles of Home (master `.answer-option`,
  Suggested on its tile, "Write your own…" under them): one look on Home and on the ticket page. With no helper tool
  set up the bar holds "Set up a helper" where Start was; no greyed Start in any state.
- ticket-start.html?start=badsettings (ORCH-5110): `.orch/config.toml` cannot be read. One card names the file, the
  line and the fix; no "No helper is set up yet" and no "Set up a helper". It goes by itself once the file is right.
- ticket-review.html (W4): one Result card. The result first, then "What was done" with its evidence, then Looks good
  and Send back under it. No verdict buttons in the header and no Continue in Review.
- Every ticket page (W5): the step is called Review (pill, stepper, history) and the switch reads "I review the result".

## Top right of a ticket: built as draft A (ORCH-2179, owner pick 25 Nov, drafts-v2 lane workspace-topright-2)

One header in every state, on the title's left edge: a line above the title (key, kind, the state word; a click on the
state word opens Move to), the title, one sentence, the start's cost, then one bar on the master `.btn-bar` grid (4
across, 2 per row on a phone): **Open in Live** (filled; "Watch in Live" while a helper works), the state's own action
(Continue / Start helper, Stop while a helper works, Reopen, Answer, Mark Done), **Ticket chat**, **Actions**. Actions
holds "Move to" (every place, the current one ticked) and "This ticket" (Copy link, Make a copy, Add a sub-ticket,
Repeat…, Properties on small screens) side by side, plus "For developers" (the two terminal commands) while a helper
works. No "⋯". In Check, Looks good / Send back stay as a row of their own under the bar. Drawn in
`ticket-idle.html` and `ticket-working.html`; product shots in `shots/topright-a/`.

## ORCH-2051: Replaced by, type a key to jump (25 Nov)

- `ticket-idle.html`: More ticket actions › Move to Superseded opens the product's "Which ticket replaces it?" dialog
  (Replaced by, Cancel, Move to Superseded). The dialog opens with focus on the choice. Typing a whole key (ORCH-97)
  jumps to that ticket; typing never chooses, Enter or a click does. The long title and the long word wrap in full.


## The owner's decisions of 28 Nov (walk-28nov, batch b303, built in the product in the same pull request)

Every ticket page here draws its tabs through `ticket-sections.js`, so the four changes below show on all of them.

- **O-07 (A) Overview is one compact screen.** State and whose turn it is (the header), In short, the result (one file shows
  itself, the others are rows), the tasks as one line ("2 of 2 tasks done · Open tasks"), the last three events under
  "Latest" with "Show all N in Activity", and Looks good / Send back under the result. No task list, no write box and no
  history on the Overview: the history is on Activity only, the chat on Ticket chat only. This reverses the Overview
  history of ORCH-777.
- **O-12 (A) one task list.** The compact form (a mark, the title, one grey line of evidence, the state word) lives on the
  Tasks tab only.
- **O-10 (B) Files is a list.** One row per file with tags (Result, Evidence for task 2, Added by you), kind, size and
  date; the column heads sort; a click on a row opens the file viewer. No tiles, no preview pane. It is the master's
  file list (`.files-mid`, `.files-head`, `.files-row`), the same rows as the Files page.
- **W-031 (B) Properties: every label above its value** (the master's `.rail-long` row). Nothing folds: no "More", no
  "Show more". A switch keeps its label beside it.

### ticket-review.html

- **W-030 (B):** the note (Survey results) shows itself; the data file `survey-answers.json` and the presentation are one
  row each. A code or data file shows itself only when it is the only result.
- **O-09 (D):** the presentation itself (`survey-deck.pptx`, "Presentation") is a row with Open and Download; no pictures
  stand in for it.
- **W-028 (A):** Looks good is the one filled button, under the result; "Your turn: look at the result." in the header
  jumps to it. (In the product "Open in Live" is outlined in this state.)
- **W-033 (A):** under the summary one computed line, "Since then: pull request 43 merged on 27 Nov." The summary itself
  stays as the helper wrote it and the state stays Review.
- **O-12:** the evidence under the result is one line plus only what is not plainly passed (here the part of "Done
  when" no task covers); each task's evidence is on the Tasks tab.
- **W-029** has no page of its own: choosing Done in Actions (or on the state word) on a ticket that is not in Review
  shows this same Result card first, with "You chose Done. Look at the result first: Looks good finishes the ticket."
  and the buttons Looks good / Not yet.

## O-08 improved (28 Nov, owner after the preview: "a scroll bar and then the menu hidden behind if you click Add")
Properties › + Add is a `details.menu.menu-layer` (master, `UI.placeMenu`): the menu opens in the top layer, never cut
by the Properties column (which scrolls by itself), no extra scroll bar, above the Live bar. Every ticket page here
carries the class. Click-through: `clickthrough/features/a-ticket-add-menu-layer.cjs`.

## O-07 improved (28 Nov, owner after the preview: "the ticket history like a chat is not there anymore, why")
The first build of O-07 removed ORCH-777's chat-like history from the Overview and left only the plain list on
Activity. It is back as the **Conversation** (master `.history-scroll.fill`, `.history-msg.mine`): oldest at the top,
newest at the bottom, in its own scrolling area that ends at the window foot. It is a Conversation tab beside Overview
(owner picked this, 28 Nov); the Overview's Latest shows the last three (newest at the bottom) and "Open the
conversation". Mockup: `ticket-review.html` (Conversation tab). Click-through: `a-ticket-conversation.cjs`.

## O-12 improved (28 Nov, owner after the preview: "the menu to manage the asks is not nice, maybe some more drag and drop, compacter, nicer to edit")
Tasks tab: one line per task (grip, the tick at the left, the title, one grey snippet, a word only for Working, a quiet
"…"). Drag a row to its place (`[data-drag-row]`, master drag states); Alt+↑/↓ on the title or Move up / Move down in
"…". A click on the title edits it in place (Enter saves, Esc cancels); "Won't do…" asks its reason in the same place.
The field to add a task is always under the list. Click-through: `a-ticket-tasks-manage.cjs`.

## O-10 improved (28 Nov, owner after the preview: "an option to big preview or list; challenge the view, not detailed enough")
Files tab: List / Big preview. The list is grouped like an explorer (Result, Evidence for tasks, Added by you) with
the kind icon, name, tags, size, changed and "Added by", the helper run under the name, and the pictures made from an
original (the slides of a .pptx) indented under it. Big preview: the list as a narrow column, the picked file large
beside it (master `FileViewer.inline`, the same renderers as the viewer), Open big / Download / Copy link above it.
Mockup: `ticket-review.html` (Files tab; `?files=preview` for Big preview). Click-through: `a-ticket-files-explorer.cjs`.
## Fits one screen again (improve 28 Nov, owner: "the ticket detail page does now not fit anymore on a screen size, it is auto really big and has a vertical scroll, why")
Measured in the running page at 1440x900 with the Live bar: a finished ticket was 1181 px tall (header 259 px, every
button 44 px tall, the Overview's Latest spaced like the Activity list, 185 px of empty room under the page), a
result with five files 1704 px with Looks good under the fold. Now: buttons of a desk window are the desktop size (44 px
only on a touch screen or a phone-wide window, W-006), the page reserves the Live bar's room once, Latest is three
short lines, the Result's extra file rows scroll inside their own area (about two rows show) and the one file that
shows itself is 168 px high, and a plain ticket without sub-tickets has no "+ Add a sub-ticket" row (Actions has it;
an epic or a release keeps "+ Add a ticket"). The static pages here follow (the row is gone from the three prepared
states; sizes come from `pages/ticket.css`).
## Re-check of the 28 Nov improvements (owner's stand-in, 28 Nov late)
Looked at again in every layout (1440, 1920, Live bar, Focus panel at 40 % with the menu open and closed, 390). Fixed:
a result that waits for review still scrolled at 1440x900 (275 px) and 1920x1080 (95 px): under such a result the
Overview has no Latest (it only repeated "tasks finished, moved to Review"; Conversation is one click away), the extra
result rows end on half a row instead of a 10 px sliver, and in a short wide window (up to 940 px high) the preview
keeps 96 px, one extra row shows and the line that explains the two buttons is left out. Files > Big preview: the list
and the picked file scroll inside the window above the Live bar (the page was 213 px too tall). A Latest line longer
than 140 characters ends with … (it was cut mid-word). Inside Review's ticket panel the buttons keep their words on one
line. The Conversation is its own tab only (way B and `?conversation=` are gone). Pinned by `ticket_fit_28nov.test.js`
and `a-ticket-compact-28nov.cjs`.


## ORCH-3022 (7 Dec): `ticket-keys.html`, the Keys row

The ticket after Keep it as a key on New ticket (`../board/new.html?key`): the Properties column has a Keys row with
the key's name, Remove, and "This ticket's helper can use it; every use is listed in Activity." Remove hides the row
and the toast offers Undo (`ticket-keys.js`), as `pages/ticket.js` does with `ticket.key`.

## ORCH-4061 (13 Dec): `ticket-starts-when.html`, a ticket that starts after another one

`?s=waiting`: status line "Starts when ORCH-12 is in Review.", the card "Claude starts by itself when ORCH-12 · … is in
Review. It gets that ticket's summary and results.", "ORCH-12 is Working now.", Start now and Remove the wait.
`?s=waiting&ref=ORCH-24` (ORCH-5104): the other ticket itself only waits: "ORCH-24 is Waiting now.", never Needs you.
`?s=waiting&ref=ORCH-27`: the other ticket was dropped and orch has not asked yet: "ORCH-27 · … was dropped. Start this
ticket anyway, or remove the wait.", and the status line "Waits for ORCH-27, which was dropped."
`?s=other`: the other ticket, "Next: ORCH-61 · … starts when this is in Review." `?s=dropped`: the core's one question
"ORCH-12 was dropped. Start ORCH-61 anyway, or drop it too?" in the question card. Looks: kit `.wait-card` (`.next`);
product `pages/ticket.js` ticketStartWhenCard (`starts-when.js` here).
`?s=waiting&away=1` (ORCH-5470): the other ticket is in another workspace. Status line "Starts when ORCH-12 of Marketing is
in Review.", the card "Claude starts by itself when ORCH-12 of Marketing is in Review. It gets that ticket's title and
status." and "That ticket is in Marketing, not in this one. Marketing tells this workspace only when its person allowed
it.": no link, no status of a ticket here with the same key, no "not found", no summary promised. A board tile says
"Waits for: ORCH-12 of Marketing". Product: `pages/ticket.js` ticketStartWhenAwayCard, `helpers.js` waitOf.
`?s=waiting&line=1` (ORCH-5430): a person started it all the same and every helper place is taken. Status line "Waits in
line for a free helper place."; the card stays. Product: `pages/ticket.js` ticketStripModel.

ORCH-5105 (23 Dec): `?s=byhand` and `?s=ready` are the same card while no add-on here starts waiting tickets: it says
that the ticket waits and to press Start now, then "This ticket can start now." New ticket: `new.html?after=ORCH-12&auto=off`.

## Drop place (ORCH-4281, owner picked draft A on 16 Dec)

- ticket-working.html, ticket-idle.html, ticket-keys.html: the drop strip under the ticket's buttons (`.drop-strip`
  around a `layout:'box'` composer, kit composer.css). At rest one row (words, Choose files, Record); a paste or a
  file opens it in place with Add to ticket. After Add one line: "Added to <title>. Not sent to the helper." (or
  "The helper reads it." / "The ticket stays closed.") with Undo. The three drafts are in git history (ORCH-4281).

- 17 Dec 2026 (ORCH-4312): `ticket-keys.html?edit`: a ticket's text (title, note, done-when) refused on edit for one
  password or token keeps its box under the same offer as New ticket: "Keep it as a key and save", "Remove it myself"
  (the box again with what was typed, the line selected), "Change name", "Cancel" (the old text stays). After the press the text says
  [key shop-admin] and the Keys row shows the key. Product: `pages/ticket.js` (`keepInline`), core `orch ticket edit
  --keep-key`.
- 24 Dec 2026 (ORCH-5705): on a phone the Actions menu opens wholly inside the screen: it is a kit `menu-layer` menu, as
  the Review card's More and Files › What is included. A long word (a file name, a link) wraps inside the answer card. A
  ticket with two waits names both in its status line: "Waits until 1 May 2031, 08:00, or starts when ORCH-12 is Done."
  Click-throughs: `l-phone-menus`, `a-files-about-menu`, `a-ticket-answer-long-word`, `a-ticket-two-waits`.

## One chat (ORCH-4701, owner picked draft C)

- `ticket-chat.html`: the ticket with its chat beside it; the line under the panel's head says it follows the page.
- `ticket-chat-others.html`: Other chats with the filter. `ticket-chat-held.html`: words not sent yet hold the chat. `ticket-chat-question.html`: the card asks, the chat only says so.

## A hand-over and its result on the asking ticket (ORCH-5126, 24 Dec 2026)

- ticket-review.html (Conversation tab): a task handed to another workspace is one event line ("Claude handed a task
  to Fernscout"); what that workspace sent back is its message, with its name and a Workspace tag (master
  `.history-msg`, `.tag`). A file it sent is a file row inside that message and a row on the Files tab. Product:
  `pages/ticket.js` (`convPeer`); core puts the file on the ticket (`relay._route_peer_text`).
- 25 Dec 2026 (ORCH-5860): on the Files tab that file is in its own group, "From another workspace", with the
  workspace's name under Added by; it is no result of the helper here.

## 26 Dec 2026: a request from another workspace (ORCH-6261, draft A of ORCH-6257)

`ticket-request.html`: the card with Do it, Answer only and Decline, each tile says what happens, nothing preselected;
under it the answer that waits for Send (Change opens it for editing), Declined with Add a reason, and the asking
ticket's rows with one state each. Look: the kit's answer tiles, `.answer-more` for the small buttons under them.
- 26 Dec 2026 (ORCH-6227): `Pin` / `Pinned` beside Actions. `I review the result` switched off says under it "Off: orch may
  accept the result without you."
- 26 Dec 2026 (ORCH-6262): `ticket-request.html`: no Always button; the sender's first line with `Their whole message`
  under it (plain text), and the quiet line to Settings after Do it and on a ticket the rule started.
- 28 Dec 2026 (ORCH-4383, draft A): `ticket-working.html?sandbox=ask`, `problem`, `allowed`: what the sandbox stopped the
  helper at, on one card at the top, each place with its own Allow for this ticket and no suggestion; what is allowed stands
  after Progress with Take back. Product: `pages/ticket.js` (`ticketStopped`, `ticketAllowed`), core `sandbox_allow.py`.

### ticket-setup.html (ORCH-6421, draft R of ORCH-6356, 27 Dec)

- The ticket right after Create ticket. orch writes title and tasks and chooses what fits; the person only takes out (×,
  then Undo) or adds (Also possible, More options). `?step=writing|ready|wait|none|unclear`.
- The bar: Setting it up…, "All set. Your helper starts now." (no countdown, ORCH-7021), Waiting, or why it has not started. Start now, Wait (also
  Escape), Delete ticket; Full page once it does not start by itself. On a phone it stands on the tab bar.
- What goes to other people says "Shared only after your yes." and stays chosen: only that step waits.
- "What you get" is an example made of labels only, never facts; no picture for a bug or a question. On a phone it is
  cut short, with "Show it bigger" / "Show it smaller" under it.
- A guess ("Assumed", "Not known") is changed with a click. Save makes it "You said", and the helper reads it as the
  person's words; Escape or Cancel leaves it. Until the start only.
- On the normal ticket page: what was chosen with Skip this, and what the text only speaks of ("no survey", a quoted
  mail) as a dashed row, "Your helper leaves this out until you add it.", with Add.
- No plan came back: it starts all the same, and the helper plans from the person's words (ORCH-7021). An unclear wish
  still waits.
- It does not start while something is open or typed, and a few seconds after that it does. The computer starts it, also
  with the tab closed or the phone locked.

## Links: the site a link goes to (ORCH-6451, #6853)
- ticket-prepared.html: a link that does not go to the own site of a known tool names its site after the title ("Price list  shop.example").
  The title gives way first. A title that starts with the site does not say it twice. Hover and the screen reader get the whole host.

## Stopped halfway, and replaced (ORCH-6585, owner's yes on the list proposals-1-jan, 28 Dec 2026)
- `ticket-stopped.html`: a helper worked on the ticket and stopped before the tasks were done: "The helper stopped before it was
  finished." with Continue helper as the filled button (its line: "Press Continue helper to go on. This uses paid helper time"). With a
  conversation that can go on it stays "Paused" with Continue (ORCH-1696).
- `ticket-replaced.html`: "Replaced by WS-4 New price list · today 15:41", the name is a link to that ticket.
- An answer waits 5 seconds with Undo on the ticket page too, as on Home; leaving the page sends it.

## Result card of a permanent ticket (ORCH-7035)
A ticket that stays open for good (kept open, or its repeat runs a script) in Review: the usual Result card with Close it turned off,
Keep working as the main button, and one line above the summary: "This ticket stays open for good, so it is not closed
as finished work. Press Later on Review, or move it back to To do." Master parts only, no new style.
On its Review card Close it has the same off look (the kit's disabled colours); a press says why.
