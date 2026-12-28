- Merged the B board with five readable scrolling columns, inline search, owners, real times, and pending changes; aligned List and New metadata. Kept the alternative.
- Shared snapshot: 3 need you; Anna and Ben own tickets; Helper is the helper. Newsletter 23 min; survey 12:26; sign 12:32; typo 12:27; question 27 min.
- Motion: retain entry, progress and status transitions; honor reduced motion. Preview stays collapsed until requested.
- Performance target: no new dependencies or external network requests; interactions below 100 ms and animation frames below 16.7 ms. Loading and empty states remain available through the Preview pill.

## Revised after the owner's comment (13 Nov)

- `new.html`: Helper choices now have different names and a short description: everyday tasks, coding, or writing.
- `new.html`: Added a small calendar with month controls and Today, Tomorrow, Next week and No date choices.
- `new.html`: There is no reason to limit a ticket to four files, so you can now add as many as you need, up to 100 MB each.
- `new.html`: Files can be picked or dropped in, added over several visits, and removed individually from a compact list; loading, empty and motion previews remain available.


## Revised after the owner's comment (13 Nov)

### board.html

- The ticket window now shows its reference quietly without a Details toggle.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

- A due with a time reads "Due 18:30" on a card, and "Late since 09:00" in the warning colour once it has passed (the ticket page Due row shows the same words).

### list.html

- Put Changes to add on its own line beneath the ticket title and removed the repeated status line so the words do not run together.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### new.html

- Showed the optional completion field plainly and hid the native file input visually while keeping the styled drop zone and keyboard access.
- The completion condition is optional; people can describe what should be true when the work is finished.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### opus-board.html

- The alternative board now shows the ticket reference plainly in its ticket window.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### board.html
- Added the same working phone-question switch as Home to keep the sidebar consistent.
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### list.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### new.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Replaced the local calendar with the shared date picker; arrow keys move between days and choosing a date returns to the form.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.

## Revised after the owner's comment (13 Nov)

### new.html

- Kept the shared calendar and connected its popover to the shared Escape handling; Escape closes only the calendar and leaves the New ticket window open.
- The No date button stays clickable and toggles the calendar; clicking outside closes it and returns focus to the button.
- Checked date selection, arrow keys, clearing the date, focus return, and loaded, loading and empty previews at 1280 × 800.
- Ran `node /Users/lume/orch-dev/state/ux-challenge-1113/mockup/base/scripts/qa-components.cjs 1280`: all 60 pages passed, including `board/new.html`, with no reported problems.

## Owner feedback 14 Nov (lane owner-fb-v2)
New ticket: 560 px, the box starts at 3 rows and grows, Start opens the new ticket, Save stays on the list (`../sweep/d-new-ticket.html`). Files tab: `../sweep/d-files.html`.

- A Working ticket with no news for 6 hours shows "No news since 09:20" (day first when not today) on its card and in the list, on its ticket page ("Your helper is working. No news since 09:20."), and as a quiet row on Home that is not counted as needing you. Open the ticket with `?quiet=1` to see it.
## Fix wave 15 Nov (b4)
Save ticket (then "Save without starting") shows "Saving…" on the button at once and then opens the new ticket, like Start. Viewer button is "Copy link" (no hint; ORCH-907). Files show the title given when attached, the file name small underneath. Shared links row buttons are always visible (no hover rule).

## ORCH-14 (16 Nov): several tickets at once (epic)

### new.html

- Under the files: "＋ Split into parts". Each click adds a "Ticket N" box with its own text, files and Remove; the button then reads "＋ Add another part" and a line says the ticket becomes an epic. On Start the epic is made first, then one ticket inside it per box; one helper run goes through them in order. The epic page lists them under "Parts of this ticket"; the board card says "Epic · N of M done"; a ticket inside says "Part of …".

## ORCH-156 (17 Nov): existing tickets under an epic, no empty epic box, order inside a lane

### new.html
- An empty "Ticket N" box stops the save with "Ticket N is empty. Write what needs doing in it, or remove it." (it used to drop out silently, and an epic with only empty boxes became a plain ticket). Nothing is made until it is filled or removed.

### Ticket page (Properties, Add a ticket)
- Properties has "Part of" (it replaces the "Sub-ticket of" line): a select with "Not part of another ticket" or any open ticket, epics first (marked "(epic)"), never the ticket itself or one inside it. The header line "Part of …" follows it.
- An epic's "+ Add a ticket" window keeps the title box and adds "Or pick a ticket that already exists"; picking one hides the title box, Add moves that ticket in.

### board.html
- Inside a lane the person drags a card above another to put them in order (a drop on empty space puts it last); the order is kept per lane. Cards that came into the lane since stay on top. The card's ⋯ menu adds "Move up" and "Move down" under the lanes (by keyboard, no dragging), only where the card can move.

## Revised after the owner's answer (16 Nov, ORCH-62)

### list.html

- Every ticket sits in the group of its own status; a ticket that only waits for another one has its own group "Waiting for another ticket" with "Waits for ORCH-12" under the title.
- Steps read "3/4" with a bar, on one line. No Status and no Owner column (the group says the status); a chip only for an Idle or Blocked helper, with "Nothing running for 18 min".

## ORCH-69 (owner picked A, 16 Nov)
- Board and list cards carry no Start helper or Resume button: starting a helper costs budget, so it is never the easiest click. A To do card shows its title, its line and its meta only; a paused card keeps its "Paused" line. A helper starts from the ticket page (Start helper / Resume) or from Home. New ticket keeps Start and Save.

## Phone (17 Nov, ORCH-73)

- `list.html`: up to 720 px the table gives way to grouped short rows (master `.short-group`): number and title, one fact, Answer where you are needed, else steps n/m or an Idle chip. The List/Board switch shows only on wide screens.
- `list.html`, `../home/home.html`, `../review/review.html`, `../ticket/ticket-working.html`: the phone bottom bar (master `.tabbar`) Home, Tickets, Review with the one needs-you number, More opens the side menu.

## ORCH-185: no lost input or silent cuts (17 Nov)

- New ticket: text typed and then closed with Cancel, Esc or Back is kept and comes back the next time with "Your unsent text from before is back. Discard".
- New ticket: an added picture shows a small thumbnail in its file row (kit `.thumbnail`).
- Date picker (kit): today is marked with a ring and `aria-current="date"`; it opens as a small 340 px popup, not the 480 px dialog width.
- `new.html` and `new.js` show the draft line with Discard and the picture thumbnail.
- Board: a sub-ticket that has its own card in the same column is no longer listed again inside its parent's card; sub-tickets in other columns still are.

## Releases (ORCH-37, owner picked "a release is a parent ticket", 17 Nov)

- `list.html`: a release is its own group above the status groups ("Release 26 · 1 of 4 done", Open release), with its epic, the epic's tickets and its other tickets as one tree; each row carries its status chip. Finished releases start folded.
- `../ticket/ticket-working.html`: Properties has a Release switch under Part of; Part of offers releases first, marked "(release)".
- ORCH-906 (owner picked it, 20 Nov): an epic or a release carries a small "Epic" / "Release" chip (kit `.chip`, like the status chip) after its title in the list row and on a board card without sub-tickets, beside the ticket number in the ticket page header (in the line above the title while a helper runs), and first in the phone row's fact line ("Epic · 4 min ago") (a card with sub-tickets already says "Epic · n of m done"). A release with no tickets yet reads "Release 27 · No tickets yet", not "0 of 0 done". `orch ticket list` puts the kind first in the brackets; `orch ticket show` has an "Epic:" line as it has a "Release:" line.
## Triage button (ORCH-151, 17 Nov)

- `board.html`, `list.html`: a Triage button beside the page title. It opens a small menu that says what happens and lists the lanes with their counts as tick boxes (Backlog to Check ticked, Done, Won't do and Superseded not); Start triage opens a dated Triage ticket and starts one
  helper that goes through every open ticket (brings it up to date, groups related ones, closes what is no longer
  needed). Owner (17 Nov): not only open tickets, also backlog, running and other lanes, by choice. Shown only while tickets exist, never on a shared copy; a second click while a Triage ticket is open
  says so in a notice.
- Owner 17 Nov (more compact, draft B picked): count and Start triage on one line, the lanes as tick boxes in two columns, one short line under (master `.menu-pop-wide`).
- Owner 18 Nov (ORCH-1096): Start triage turns into the kit's busy button (spinner + "Starting…") and the menu stays open while orch opens the ticket (about a second); then the new Triage ticket opens at once and the helper starts there ("Getting started…"), as with New ticket. No more grey button and a 30-second wait.
- Owner 22 Dec (ORCH-4963 option A, built in ORCH-4983): the menu shows what the fixed rules found before the click, one line per rule with what happens under it, and one button, Triage now (`orch triage`, no helper). Built and only the merge left: waits for its pull request; every step ticked and merged: Review; a day that has passed: To do. Waits for a Backlog ticket, closed parent, no change for 14 days and look-alike titles are one card on Review, each line with its own answers. "Undo the last triage" shows while something can go back. Nothing found: "Nothing to triage". An open card: "Answer the card on Review". Start triage with a helper is one fold below. The automation add-on runs the rules every night.
- 22 Dec (ORCH-4959): the menu is a kit `menu-layer`, so on a phone it stays inside the screen.
- `queue.html` (ORCH-4959): a ticket others wait for that is not in line shows by its title, once, with all that wait for it under it.
- `queue.html` (ORCH-4982, owner picked A on ORCH-4962, 22 Dec): every open ticket has one place. The sentence counts them all; Built, waits for the merge is folded; Next in line shows 8 rows and At a set time 3, then Show N more; one Waiting card has a line and a number per reason, and a chain that cannot start stands open with its reason and Move to To do.
- `list.html` (ORCH-4985, owner picked A on ORCH-4961, 22 Dec): what is built, not started and waiting. The view chips follow the work and carry the number of tickets a click shows; Built, waits for the merge is folded (its number is the Queue tab's); Pull request needs work stands apart; To do holds only what is not started; Waiting is one folded line per reason, and a wait that cannot end stands open and says so in the warning colour. This week and Blocked are no chips any more: Home's link to the blocked tickets still opens them.


## Manager view (ORCH-189, owner approved 17 Nov)

- `list.html`: Due column (red when past, amber today) and Time · cost column (helper time and money at list price);
  quick views This week and Blocked; the Blocked pill also for an old question, no news for a day or past due.
- `../usage/usage.html#work`: Helper time, Cost, Tickets finished, Blocked now and a By person table on top.
- `../ticket/ticket-change.html`, `ticket-question.html`: Time · cost in Properties (the helper's first-run estimate
  beside what it took so far).
- ORCH-297: a ticket nobody started shows "Before Start: about 20-40 min · $2.00-$4.00" in the same Time · cost
  line (the middle half of this workspace's finished tickets; none until 3 are finished). Insights gets one bar,
  "This week against the budget" (now a line on the subscription in `../usage/usage.html`), read from the weekly limit set in Usage; no bar when
  Usage has no weekly limit or reading.
## ORCH-240 (17 Nov, owner's words)

- The filter "Group" is now "Part of", with "Any ticket" for no choice; the list column "Steps" is "Tasks".
- The to-do lines of a ticket are "tasks" everywhere ("+ Add task", "2 of 5 tasks", "Added a task"); the
  sub-tickets of a plain ticket are headed "Sub-tickets".
- The board fits at 1440: lanes shrink to 210 px, empty lanes to 76 px, empty Won't do and Superseded lanes
  are hidden until they hold a card. A sub-ticket with its own card is not listed again in its parent's card.
- On the phone the List/Board switch shows too; the Board is lanes side by side that you swipe.

## Prepare words in the list (ORCH-742, 19 Nov)

A saved ticket in Backlog says quietly where Prepare stands after its title: "· Preparing…" while the helper reads the
links, "· Prepared" once it filled the ticket (described by the helper, not checked). ORCH-20 and ORCH-21 show it; they
open the Prepare states of the ticket page (`../ticket/ticket-prepared.html`, `../ticket/ticket-preparing.html`).
- Big workspaces (ORCH-523): every group and lane draws its first 50 rows (lanes 30) and ends with a quiet
  "Loading more…" line; the next rows come when it scrolls into view. Done counts every finished ticket and
  brings older ones from the server a page at a time. A typed search runs on the server over every ticket.

## ORCH-576 (owner picked draft C, approved 18 Nov): status rows

- `board.html` now draws the board as status rows (`board-rows.js` with the data in `board-rows-data.js`, kit classes
  only): every status is one row of small tiles, the most urgent first: Needs you, Check, Working, Waiting, To do,
  Backlog, Done, Won't do. A row shows two lines of tiles, then "Show N more"; Done and Won't do start folded.
- A tile is the title (2 lines, ticket key in front) and one line: tasks ("2/5 tasks"), ONE signal, "Part of: <title>",
  one add-on icon, the ⋯ menu.
- The signal, most important first: Answer, Test results, late date, what the helper says (quiet, stuck), "Replaced by",
  "Finished today", "Waits for", "Until 21:00", Paused, the parts bar.
- An Epic or Release has a tag in front and a parts bar "1/3 done" instead of the tasks; the bar opens the list of its
  parts. A part says "Part of: <title>"; one click shows "Parts of ..." with a scope bar and "Back to all tickets".
  "Waits for" and "Replaced by" show the two tickets side by side the same way.
- The add-on icon is the most important add-on fact (red failed, blue running, green fine); a number says how many;
  a click opens all facts. One icon per tile, none when no add-on has anything to say.
- Moving: drag a tile onto a row (the row says "Move to <row>"), or ⋯ > Move to, Move up, Move down. Waiting asks
  "Wait until when?". Every move shows a toast with Undo; tiles glide to their new place (not with reduced motion).
- Phone: one column of tiles, the ⋯ stays visible, a strip of row names at the top jumps to a row.

### new.html (ORCH-1852)
- Order: title, "One sentence is enough. Everything below the buttons is optional.", then the request and its buttons side by side (stacked, buttons right under the text, on a phone): What needs doing? beside `[Save ticket]` and, with a helper, `[Start now]` under it. One or two lines under them say what the buttons do. Then "Optional": files, Split into parts, Helper, Due date, Show me the plan first, Human review needed, Done when, and `[Cancel]` at the end. Nothing is hidden behind a toggle.
- Save ticket is the filled button and the default for Enter with Cmd or Ctrl. With a helper: "Save ticket puts it in Tickets. Your helper may prepare it with a short plan; no work starts." (prepare on save off: "… as you wrote it. Nothing starts.") and "Start now has your helper begin the work at once. This uses its time and may cost money." Start now is outlined, never the default.
- Preview pill "No helper" (`?helper=none`): no Start now, no Helper row, and "Save ticket puts it in Tickets. No helper is set up yet, so nothing is prepared or started now. Set up a helper".

- `?helper=badsettings` (ORCH-5110): `.orch/config.toml` cannot be read. The line under Save names the file, the line and
  the fix, and says a ticket cannot be saved until then.

### new.html: one button (ORCH-6421, draft R of ORCH-6356, 27 Dec)
- Replaces the two buttons below: one button **Create ticket** under the text, with "orch sets it up and starts it. You
  can change, stop or delete it there." Split into parts, Start after a ticket, Space, Helper and the optional settings
  are folded under **More**. The ticket then opens as `../ticket/ticket-setup.html`.
- With parts or Start after a ticket, orch chooses nothing. No helper: the button is Save ticket and nothing starts.

### new.html: option A (ORCH-2162, owner 25 Nov)
- Two columns from 1000 px: left the request, its files in a row (each chip with its kind), Add files and Split into
  parts, the parts as short "Part 1, Part 2" rows, then Save ticket and Start now side by side with one line each and
  "Show me the plan first" under Start now; right the helper list and the Optional box. One column on a phone with the
  helper as one row right above the buttons. The page links the product sheet `web/pages/newticket.css`.
- Owner comment: the helper list names only the helpers this workspace has, without "good at …" lines.
- Preview "No helper" (`?helper=none`): no helper box and no Start now; Optional takes the right column and holds the
  plan choice.
## Pick several (25 Nov, ORCH-2034)

### list.html

- Each row has a checkbox in a first column; the box in the header picks every shown row (mixed when only some are).
- While rows are picked, the bar from the master (`UI.bulkBar`) stays at the foot of the screen: "3 selected", Status, Priority, Epic (menus that open upwards), Clear. One click sets it for all of them; one notice with Undo.
- By keyboard (ORCH-5117): the next Tab stop after a ticked box is "Change 2 tickets" (seen only while it has the focus); Enter goes to the bar. Escape unticks all and the focus is back on the row.
- Status offers Backlog, To do, Working, Review, Done and Won't do. Waiting and Superseded ask something per ticket and stay on each ticket's Move to.
- Wide screens only: the phone list has no checkboxes. Open `list.html?pick=2` to see two rows picked.

## Tickets page polish (ORCH-2091)

- `list.html`: the toolbar is two steady rows at every width: List/Board/Calendar, Person and search on the first,
  the view chips (All … Done this week) on their own row under it; the table starts one gap below.
- An empty workspace shows only the master empty state (one sentence, one New ticket button), no toolbar.

## Tickets list and Board after the walk of 28 Nov (O-13, O-14 D, O-15 C, O-16 C, W-022 C)

- `list.html`: no button on a row or a group line; each row ends in one state mark (icon and one word) in its own State column; Open release is a plain link. "Top tickets only" (off at first, `?top=1`) hides sub-tickets; improved 28 Nov: a switch with its words and the number it hides ("hides 30" / "30 hidden") at the end of the view row, kept per person. Under 900 px of page area the table gives way to the compact two-line rows with the mark at the right edge (the same rows as on the phone). Every group opens and closes on each click.
- `board.html`: a card is two lines: the title on one line with the add-on icon and the state icon top right (its word for screen readers and on hover), then tasks, one state word and "Part of: …". No Answer or Test results button; the card opens the ticket. "Top tickets only" works here too.

## Work and Ongoing (ORCH-2581, owner picked draft B, 30 Nov)

- `board.html` and `list.html` start with the master tabs Work · Ongoing (count). Work is every ticket that gets
  finished; `?shelf=ongoing` shows only the tickets that never finish, in two groups: Repeating (repeats by itself:
  "Next today 07:25 · every 5 minutes" or "Paused") and Kept open (a person chose Keep open in the ticket's ⋯ menu).
- Ongoing rows are not lanes: no dragging, the ⋯ menu offers Open ticket and Stop keeping open (a repeat has neither).
  A work ticket's ⋯ menu has Keep open. A ticket of Ongoing with a question still shows in Work's Needs you.
- Data: the six role tickets of this workspace on 30 Nov (ORCH-733, 279, 114, 121, 122, 123).

## ORCH-3022 (4 Dec): drafts for "Keep it as a key" on New ticket

`draft-3022/index.html` lists three clickable drafts of how New ticket offers "Keep it as a key" when the text holds a
password or token (the key for one ticket shipped on ORCH-3003): `a.html` one click in the refusal, `b.html` a small
window with the name and the line before and after, `c.html` offered while writing with the key as a chip beside the
files. All three end on `ticket.html`, the ticket with a Keys row (names only, Remove). Drafts only: `new.html` and the
product are unchanged until the owner picks; the pages are copies of `new.html` and `../ticket/ticket-idle.html` with
`draft.js` / `ticket.js` on top, and go away when the pick is built.

## ORCH-3022 (7 Dec): Keep it as a key, built (the owner picked A)

`new.html` now carries draft A through `new-key.js` (open `new.html?key` to start with a text that holds a token):
Save ticket or Start now is refused, and the refusal itself carries "Keep it as a key and save" (or "and start"),
"Remove it myself" and "Change name". One click keeps the value as a key for this ticket, the text says
[key shop-hook], and the ticket opens as `../ticket/ticket-keys.html` with its Keys row (names only, Remove with Undo).
The product: `pages/newticket.js` (the offer), `pages/ticket.js` (`keysField`), the core's `orch ticket new
--keep-key` (`workspace/src/orch/keepkey.py`). The three drafts (`draft-3022/`) are gone now that A is built.
The headline is the core's own refusal sentence ("The ticket has … in its note on line 2, so nothing was saved."),
so the CLI, the page and the phone say the same thing.
- 17 Dec 2026 (ORCH-4312): the same offer for one part of an epic (`new.html?key=part`: every part is checked before the
  epic is made; the offer sits under the refused part and starts "Part 2: ") and for a long text kept as note.md
  (`new.html?key=long`: "in its pasted text on line N"; Remove it myself puts the text back in the box with the line
  selected). The edit of a ticket's text on the ticket page: `../ticket/ticket-keys.html?edit`.
- 10 Dec 2026 (ORCH-3732): New ticket while the picked helper tool is not signed in: `Start now` greyed, the line under
  it "<tool> is not signed in yet. Helpers start no new work until you sign in." and an outlined `Sign in`; Show me the
  plan first is hidden. Save ticket works as always.
- 13 Dec 2026 (ORCH-4061, owner picked variant C of draft ORCH-4055): `＋ Start after a ticket` after Split into parts
  (`start-when.js`, `new.html?after=ORCH-12` opens it). The block "Start by itself when": Ticket (open tickets, newest
  first, "ORCH-12 · title · status"), When it (is in Review / is Done), Remove, one line what happens; Save ticket
  becomes Save and wait ("Nothing starts now. When it starts it may cost money.") and Start now steps aside. The other
  ticket already in Review: the line warns and Save reads Save and start. Looks: kit `.start-when`.

## ORCH-4802
- Triage menu: says a start uses paid helper time; with a signed-out helper it says why and Start triage is off (uxcore-17).
- List: Due and Time · cost show only when some loaded ticket has one (`list.html?columns=plain`, uxcore-19).
- Phone list: no second heading line, Triage beside the title, search plus one Filter menu (view, Person, Part of, Show), the view chips on one scrolling row (uxcore-10).
- 24 Dec 2026 (ORCH-5705): a ticket with two waits names both in the list; on a phone the line wraps (kit short row
  `factWrap`) and is never cut.
- 26 Dec 2026 (ORCH-6227, owner picked draft D4): the tab Pinned (`pinned.html`, `?state=empty`): every pinned ticket as one thin
  line, Open and Closed; a click opens its story. New ticket has `Pin this ticket` (off) with `I review the result` under
  it, indented while the pin is ticked; the pin never changes that choice.
- 28 Dec 2026 (ORCH-6585): after a reload New ticket names the files that must be added again (`new.html`: "Your text is back.
  Please add this file again: window.txt"); a name leaves the line once the file is added. In the list a filter (Waiting too)
  opens every group, none is folded.
