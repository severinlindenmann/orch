- Kept the A priority layout; added question context, survey thumbnail, explicit Changes to add action, and readable progress.
- Shared snapshot: 3 need you; Anna and Ben own tickets; Helper is the helper. Newsletter 23 min; survey 12:26; sign 12:32; typo 12:27; question 27 min.
- Motion: retain entry, progress and status transitions; honor reduced motion. Preview stays collapsed until requested.
- Performance target: no new dependencies or external network requests; interactions below 100 ms and animation frames below 16.7 ms. Loading and empty states remain available through the Preview pill.


## Revised after the owner's comment (13 Nov)

### home.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### opus-home.html

- Removed the three Details disclosures and their repeated ticket references from the needs-you rows.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### home.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.
- Questions now share recommended choices, a checked written answer, an answered state and Undo; phone and desktop show the same reply.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.

## Owner feedback 14 Nov (lane owner-fb-v2)
Home: the question is body text; answering moves the card out, the next one in, the badge counts down and a toast says "Answered · Undo" (`../sweep/d-home-answer.html`). "What changed" (from completion notes) sits under the columns and replaces the Notes page (`../proposals/fb23-home-what-changed.html`).

## Review stack (15 Nov 2026)

- Needs-you block: "Review all" button (primary) opens `../review/review.html`. Its number is the same set of questions and results Home already counts; the Home total is unchanged.

## Clear old (16 Nov 2026)

- Needs-you head: a quiet `Clear old` button (only when a question is older than a week). One click hides them with the toast "Cleared 37 old questions · Undo"; the helper sees each as dismissed. No setting, no new page.

## Work that stopped short (16 Nov 2026, ORCH-26)

- Needs-you block, `home.html?stuck=1`: two rows with two one-click buttons each, built from the existing need row, no new style.
- Stuck tickets (ORCH-426), same `?stuck=1`: all work that stopped is one block at the very top of Needs you, each row marked with the Helpers list pill (Blocked, owner ORCH-2626; Idle for a helper idle under 20 min): a helper waiting on your OK on its screen, a step whose checks keep failing (Open, Remind, Start fresh), a result the Reviewer left for your check (Open), a pull request left open, an idle helper. Shown whether or not the ticket needs a person's review. The title and the Needs you pill count these rows ("4 stuck tickets · 1 idle helper" in the subtitle), and so do the top bar, Menu, the Focus bar and the wall: one number everywhere (ORCH-705); a ticket the Reviewer left for your check is that row, not also a result to check. The same stuck rows reach a paired phone as one text each while the relay is on. `?shots=1` hides the Preview pill for pictures.
  "The pull request passed its checks but was not merged, and no helper is working on it." has `Merge` (the person's own GitHub login, exactly the commit shown) and `Start helper` (`Remind` when a helper sits idle on it).
  "The helper has been idle for 14 min with nothing running." has `Remind` and `Start fresh`.
  A click answers with a toast and the row leaves. Hidden without the flag, so the shared demo count (3) stays.
- A set of review cards on one ticket (16 Nov, ORCH-65): one row with the set name (the helper's group, else the ticket), "N cards to look at", the first three proposal pictures with their card titles, and "Look at all N", which opens Review at the first card (`#card-set`).

## Factory start question (16 Nov 2026, ORCH-60)

- `home.html?factory=1`: a Factory start question is a few lines, as the owner accepted on 16 Nov: "Factory proposal",
  `Start "<title>"?`, the one-line goal, "Runs about … · needs you for about … · up to … of helper time", who asked and
  "Read proposal" (the proposal on the Factory page; the same words as there, ORCH-479). Buttons Not now, Change it, Start: same weight, Start
  last, Change it answers Edit. Never the whole proposal text on Home. Lower in the list: one row with "Read proposal".

## Factory draft ready (18 Nov 2026, ORCH-479)

- `home.html?draft=1`: a Factory draft that is ready for Plan the run waits on Home as on the Factory page: "Factory
  draft", its title, "Read the draft, then plan the run or ask for changes.", "Helper wrote it … · Read draft",
  and Plan the run, Ask for changes (same weight; Ask for changes opens a box with Send and Cancel). It counts in
  "N things need you" ("1 draft to read"). Review shows it as a card: Plan the run, Ask for changes (the comment
  sheet), link Read draft. Factory, Home and Review then show the same waiting items and the same number. Hidden
  without the flag, so the shared demo count (3) stays.

## What helpers need on Home (17 Nov 2026, ORCH-45; drawn and chosen on ORCH-43)

- Built in the product as drawn. `home.html?login=soon`: a login, connection or key that runs out within three days is
  one row in Needs you (after the first question) and counts in "N things need you": "The <name> ends on <day> at
  <time>." and "After that helpers stop on N tickets: <links>". `?login=stopped`: one that stopped working is the red
  banner at the top ("The <name> stopped working", or "cannot be reached" for a connection), "Helpers stopped on N
  tickets and start no new work: <links>" ("and start no new work" only for the main helper). `?login=several`: one
  banner "N things stopped working", the names, `See what to fix` (Settings › Helper, the list). Each thing that
  stopped counts in the title ("N things need you", manager 17 Nov), not in the Needs you badge. Nothing shows when all works or nothing was checked yet; a shared copy shows none of it.
- 7 Dec 2026 (ORCH-3402): a helper login that never passed its check here is the same Blocked now row, but says
  "<tool> is not signed in yet." and, under it, "Helpers start no new work. Open a terminal and run <command>." with
  `Sign in`; the ticket's Start reason and Chat say the same sentence, Chat's status line "Not signed in yet".
- 10 Dec 2026 (ORCH-3732, UX audit finding 1): no terminal words. The row says "<tool> is not signed in yet." and
  "Helpers start no new work until you sign in." with an outlined `Sign in` that opens orch's own sign-in window
  (Codex too: orch starts `codex login` and shows its link). The same sentence and the same `Sign in` show on Chat
  (once, above the message box; the header only "Not signed in yet"), the ticket (under the greyed Start helper), New
  ticket (Start now greyed, the sentence under it), Live (Start a helper, a chat and the manager greyed; Open a terminal
  stays) and Usage (its banner; `Sign in` opens the dashboard at `#sign-in`).
- `?login=approve` (#1549): a workspace check file that is new or changed waits for the person: the red banner says
  "The <name> waits for you to allow it" and its one button is `Allow`. The window shows what the check runs in
  full (with Copy) and Allow sends the CLI's own `orch checks approve <name> --hash <h>` with the content the page
  showed; `?renew=approve&step=approve-done` is the success line, `?renew=approve&step=approve-changed` the file that
  changed after the page showed it (nothing allowed, the rows are read again). No terminal command on the row.
- The `Renew` button is the renew step (ORCH-46). Until it is in the product, the same place shows `Check again`
  (word list #8; it runs every check once more and a toast says the new state), and `Try again` for a connection that
  cannot be reached; both outlined (one filled button per view).

## Why no helper starts (17 Nov 2026, ORCH-266)

- `home.html?addon-record`: one amber banner at the top when this computer's record of the add-ons that are on was
  damaged (ORCH-5696): "The record of your add-ons was damaged. These are off now: Relay, Publish." and `Turn on again`
  (Settings, Add-ons). It goes by itself once they are on again or removed here. With nothing off here it says "All
  add-ons of this workspace are still on. Turning one on again repairs it." and `Open add-ons`.
- `home.html?line`: one amber banner at the top while tickets wait in line and orch names a reason, as one short
  line and never the list of waiting tickets (ORCH-1100, owner picked design B on 20 Nov 2026): "Helper limit
  reached." with `Allow more helpers` (Settings › Helper), "Computer too busy to start more work.", "Usage limit
  reached." or "Disk almost full."; any other reason is shown as orch words it. Nothing shows for the short pause
  between two starts, when nothing waits, or in a shared copy.

- ORCH-1741 (owner 23 Nov, "39 things wait on you"): a ticket in Review whose pull request waits in the merge queue (or that a helper is repairing for the queue) is no result row and no count: one quiet line "N wait to be merged, nothing to do" under the list (ORCH-5734: the same words as on Review, true with no merge queue too). It comes back as a result to check when the queue gives up on the pull request. A ticket never shows two rows: an open question or "passed its checks but was not merged" takes the place of its result row; the Check card also says why the Reviewer left it and what to do (ORCH-3457: "Look at the pictures: Close it if it looks right, or press Keep working."). Merged work with nothing open and a security review with an ok close by themselves.

## Polish pass (25 Nov 2026, ORCH-2086)

- The product now matches this page for the first question: answer tiles share the row (each at most 400 px, so 1920
  is not stretched) with "Suggested" beside the answer, no extra "Needs you · Choose an answer" line under the
  Needs you badge, and the quiet button under the tiles sits on the left edge at phone width.
- Finished: the title, result and time sit close together (8 px), as drawn; links keep their 44 px touch area
  without stretching the line. No change to this page's markup was needed.

## 26 Nov 2026 (ORCH-2169, RP8 B, RP4)

- Menu labels follow the owner's naming: "Relay" (was Contacts) and "Publish" (was Shared / Shared links).
- Home needs area: one quiet notice line "New contact: Marketing, connected by your admin. Their messages are on the
  Relay page." with source "Relay" and a quiet "OK" button (same row pattern as `need-notice`). Added because RP8 B
  lets a contact the admin connected show up without a click. Relay task questions use the RP4 words
  ("Allow this task", "Always allow tasks from <name>", "Decline"; since ORCH-6254 "Do it", "Decline"); see `relay/relay.html`.

## 28 Nov 2026 (ORCH-2431, parked tickets)

- The first question has a quiet "Not now" beside "Write your own": it parks the ticket (a dialog asks until when:
  tomorrow, next Monday, in a week, a day and time, or "When I bring it back"). A parked ticket, and every ticket in
  Backlog, gives no row on Home or Review and is not in the Needs you number; its question is kept.
- Needs area: one quiet line "2 parked, they ask nothing until they come back" with Show (same row pattern as the
  sync notes line). Show lists each parked ticket with its reason ("Until Mon 09:00", "Until you bring it back",
  "In Backlog") and one "Bring back" button. On Review the question card has the same quiet "Not now" in its foot.

## Home after the walk of 28 Nov (O-01 D, CX-01, W-017, W-054 A)

- `home.html`: blocked work first ("Blocked now": one line and one action per row: a sign-in that stopped, a service work depends on, a helper that could not start, a merge that waits, a helper that is gone with tasks open on a started ticket (Continue, ORCH-5709), a helper that waits for an OK). Questions and results are one line that opens Review ("8 questions and 18 results wait in Review"); no question or result card on Home. The numbers are one row. Finished is the five newest titles with one short result each. No "What changed", "In progress" or "Not started" card.
- Helpers (CX-01): a finished ticket with nothing running reads "Finished" with Open ticket; one whose process still runs says "Ticket finished; helper still running" and keeps Stop; a run that cannot be read says "Not known".
- Preview controls: Loaded, Loading, Day one (the Start here card, ORCH-4898), Blocked, Nothing blocked. `?paused` shows the calm line of a paused automation, `?line` the full start line, `?login=soon` a login that runs out soon (quiet row at the foot).
- The rows use the product's own page sheet (`pages/home.css`), linked like `chat.html` links its page sheet.

## 1 Dec 2026 (ORCH-2660, orch far behind)

- `?behind` shows the line Home gives while an automatic update waits and orch is 20 or more changes behind (or the
  update has waited six hours): how many changes, that it updates itself at the next quiet moment, why not now, and one
  "Update now" that opens Settings > About & updates. Same banner as the note after an update; it has no "Got it" and
  goes away when the update ran.

## ORCH-4802

- Needs you: an open question stands before finished results, so the three rows never hide what holds up work (uxcore-1).
- A result row is headed by its ticket; the second line says what waits ("Result ready" and its first sentence, or the card's own need) (uxcore-5).
- Comment opens the result's card on Review with the comment box open and focused (uxcore-9).
- Monitor's hold row says why new helpers wait and what happens next, with Open Monitor (uxcore-12).
- Phone: More leaves out the pages that are tabs at the bottom (uxcore-13, open home.html at 390 and tap More).

## 22 Dec 2026 (ORCH-4920, owner picked A): what stands still

- `home.html?stands`: Blocked now gets one row each, only while it lasts: "No helper has started for 1 h 40 min." (tickets
  wait, a place is free, no start for 15 minutes; `Start the next one`) and "The merge queue has merged nothing for
  3 h 10 min." (pull requests wait, no merge for 90 minutes; `Open Pull requests`). The row takes the place of the line
  banner.
- The heading counts them: "31 things need you · 8 blocked", the number of the Blocked now card on every day.
- Health carries the numbers on every day ("Helpers: 4 working, 2 in line", "Merge queue: 6 waiting, last merge 12 min
  ago"), red while the row shows.
- The foot line and Review say the same: "57 wait to be merged · longest 19 h", no longer "nothing to do".

## Up to three short answers in a Needs you row (22 Dec, ORCH-4890, owner pick A)

- The first Needs you row is a plain question with three short answers: one click answers it (5 s Undo), the suggested one
  says Suggested. Long answers, more than three, cards and anything about money keep "Open to decide" (second row).

## 22 Dec 2026 (ORCH-4898, Start here on the first day; owner picked A)

- "Day one" (`?state=empty`): the Start here card with three steps (orch is set up, Sign in your helper, Write your first
  ticket) until the first ticket exists; `&helper=ready` shows it with the helper signed in. The next open step has the
  one filled button. The sign-in is a step here, so Blocked now does not repeat it. No setting; the card goes by itself.
- Not drawn here: "Set up a helper" (no helper on this computer) and "orch is checking the sign-in." (no button yet).

## 23 Dec 2026 (ORCH-5108, a ticket file orch cannot read)

- `?broken` (here and on `board/list.html`): one banner above the page names the broken ticket file and how to fix it, in
  the CLI's own sentence; it goes away when the file is whole again or deleted. Up to three files, then "And 2 more".
- `ticket/*.html?missing=broken`: the ticket's own page says it can't be read and why, instead of "This ticket is not here".
- 26 Dec 2026 (ORCH-6227, owner picked draft D4): the Pinned card after Needs you: only what is new on pinned tickets, the
  closed ones first with `Got it`; the quiet ones in one line. No card while nothing is pinned; a ticket with a row in
  Needs you is not repeated (it has the pin mark there) and a pinned one is left out of Working now.

## The page never waits for one part (28 Dec 2026, ORCH-6428)

- `home.html?late=part`: one part of the page takes too long. The page is there, that part shows what it said last, and
  the top bar says "Still loading: Settings" (two or more: "Still loading: Settings and 1 more").
- `home.html?late=all`: right after a restart, an update or a long quiet time the page shows the copy of before at once
  and says "Loading new changes" until the new one is there, by itself.
- On a phone a long name ends with an ellipsis: the top bar stays one line, so the page never moves down.
- Both use the calm word of ORCH-3772 (small amber dot, longer words in the hover text), never a banner.
- `home.html?slow`: Health says "Slow: Settings, 15 s" for 15 minutes when a part took more than 10 seconds.

## 30 Dec 2026 (ORCH-6737, somebody the owner has not matched to a person)

- `home.html?matched`: the first row of the notes card (the last one) names the browser or phone that wrote and is not matched to a person
  yet, says that nothing from it is accepted, and Match opens Settings, People. It goes away once the owner matches it.

## Another workspace asks (31 Dec 2026, ORCH-6913)

- Needs you: a question another workspace asks in a group is a row of its own ("Studio asks · Online booking page", button Answer). It opens the group's page (`../chat/chat-group-asked.html`) with one line to answer it. The product shows at most three rows; the mockup shows each kind once.
- In the workspace that asked, the question is no row. Its own decision says "Printshop was asked, no answer yet".
