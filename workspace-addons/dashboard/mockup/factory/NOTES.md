# Factory design mockup

Built screens: home, proposal, order, stop, autopilot, draft (phase 2a).

Open `factory.html` directly. Shared assets resolve through `../system/` and `../chat/`, which already exist in this monorepo. No other mockup folders were changed.

`chat-idea.html`, `edit.html`, and `defaults.html` show phase 2b+ (in-page Start via the dashboard question card, chat integration, defaults) and carry a visible **Preview** tag.

These owner-reviewed mockups preserve their local, simulated interactions and sample content. They are a design reference, not the live read-only page. The phase 2a page uses API data, renders draft markdown as plain text, and sends all answers to the dashboard ticket with `target="_top"`. No mockup interaction grants authority or changes real workspace data. Autopilot's live per-day active-time limit is a warning only (owner 15 Nov): when it is reached the page and the needs view show a plain heads-up, "It keeps going. Stop it if you want it to rest.", and nothing is blocked. The money-per-day figure stays a target until cost reporting exists.

Preview controls offer loading and empty states; Reset Factory demo clears only `orch-factory-demo` local storage. The comparison slider and pins here are simulated; live-page pins are view-only.

Built page vs mockup, on purpose (phase 2a polish): times are shown in the viewer's local time ("today 18:30", "16 Nov 19:18"); open questions are titled from the structured stop data ("Ship it?", "Check at Build"); the order page lists the answers you can give plainly under it ("You can answer: Continue or Send back"), with no Details toggle; the live page has no Talk to Helper panel, no pause/cancel/renew buttons and no per-day money figures beyond the proposal's own targets; autopilot orders show a short card instead of a run card; every decision button is a compact link to the dashboard ticket.

## Phase 2b (built)
Decision buttons on the Factory page are one "Answer" button: inside the dashboard it opens the dashboard's own native
question card in a dialog (same card and person-proof path as the ticket page; options come from the dashboard's ticket
data, never from the page). Outside the dashboard it stays a link to the order's ticket. The mockup's in-card Start / Edit /
Not now buttons stand for that dialog.

## Fix wave b5 (Factory page)
The Factory page draws its frame and the idea box at once and reads the order list after (skeleton). The draft page opens the newest version by itself, and the draft's open questions are question cards (options, suggestion, one Answer button that opens the dashboard's question card), not a list inside the draft text.

## Fix wave owner decisions (16 Nov)
The order page's Results to check card has `Looks good, all` (two or more results; one toast with Undo, the same Looks good as on each ticket). A stop item may carry an optional preview address and then shows `Open the preview` (opens the running app in a new tab).

## No empty walls (17 Nov, ORCH-72, owner card on ORCH-64)
Factory home shows what waits for you first, in one block marked `Waits for you` (drafts, proposals, stops, results). A kind with nothing in it gets no section of its own; the missing kinds are named once in a quiet line at the end: "Nothing else in Factory right now: no drafts, stops, results or running orders. They show here when they come." Running, Shipped and Saved ideas appear only when they hold something. `factory.html` home and `../sweep/d-factory-empty.html` show this.

## One review per stage (17 Nov, ORCH-335)
The per-task `Look at ...` buttons and `Looks good, all` are gone. A stage whose results wait for the owner shows ONE
card: "<Stage>: what your crew built", a Short demo row (Play the demo opens it big), one row per built task (a picture
that opens big, the task, "Tests passed" / "1 test failed" with the failed step in plain words, "Merged" / "Not merged
yet"), a Together line, and ONE `Looks good` (all of the stage's results) and `Change` (a text box, Send: the words go to
the helper on the order as "Change at <stage>: ..."). Nothing to show: one quiet line. No Details toggle. `order.html`
and `factory.html` home (booking idea) show it.

## Factory not running (24 Nov, ORCH-1857)
`factory.html?state=stopped` and `order.html?state=stopped`: the workspace's Factory process is not running. Each
started run says the one reason, "The workspace’s Factory process is not running, so the run cannot advance.", on the
list and on the order. A notice above the page says where and by whom it is started again: "Factory is not running in
the workspace “Demo”." and "Whoever runs orch for that workspace can start it again there with `orch factory start`.
Factory then starts helpers again on its started runs." There is no button: the dashboard's Start starts every add-on
of the workspace, not only Factory, and starting Factory can start helpers, so it stays a deliberate step.

## Automation paused (23 Dec, ORCH-5113)
`factory.html?state=paused` and `order.html?state=paused`: automation is paused in the workspace. A notice above the page
says "Automation is paused." (with the reason when there is one) and "Turn it on from Home" leads to the dashboard's own
Turn on. Each started run says at once that it goes on by itself when automation is turned on again, never that Factory
starts the helper again in a few minutes.

## Keeps your place on update (25 Nov, ORCH-2046)
`factory.html?state=updated` ("After an update"): the page after a background update while the keyboard was on
"Open order" of Online booking page. A new order (Gift card checkout) came in above it and Usage report changed; focus,
its name ("Open order: Online booking page") and its spot on screen stay. No skeleton, no entry motion, no jump to the
heading. `state=moved` ("Order gone after an update"): Online booking page left Running, so focus goes to the next
order's "Open order" (Usage report) and the hidden status line says it once. Every action on an order card is named
"<action>: <order>" for screen readers. Opening a page on purpose still puts focus on its heading.

## Next pause time and look options (#956, #949)
Next pause time: a started run that is working says when its next pause needs the owner, measured with no AI call.
On the order, the Stages card says "Next pause: <stage> check · around today 18:30 · you’re needed ~3 min". On Factory
home, the Running card says "Next pause around today 18:30". There is no time while the run waits on something else,
while a question is open, or when no pause is ahead.

Look options: a taste item at a pause may carry 2 or 3 looks. The pause page, item 2 (email header), shows a "Pick a look"
card. It holds the looks side by side as master decision tiles (`.decision-shown` / `.decision-shot`), and a tile opens
large. One outline "Choose a look" button opens the order's plain question, with the look titles as answers. The
pause's own answer stays the one filled button.

## Polish (25 Nov, ORCH-2103)
No Details toggles on the Factory page: the proposal's "Details · all stages, who works on it, plan & tasks" is a plain
"The whole plan" card lower down (tasks, skipped stages, hand-overs; stages and team stay in the cards above). Budget
health reads "68 % used" and "N of M min of helper time used · time waiting for you does not count". Words for a
non-developer: "your helper" (never "your agent"), "about 3 min of your time", tag words as in the question text
("your call", "can't be undone"), and a "Checked" line only when the helper checked something. Loading says
"Loading…"; the error card says what happened and offers Try again and Back to Factory.

## The state of an order, said truly (ORCH-5112)
"Read proposal" shows only when the order has a proposal; `proposal.html?state=noplan` is the page without one (it leads
back to the order, no Answer). The proposal page ends with what can be done now: Answer while a question is open, the
"Saved for later" card with Start after Not now (`proposal.html?state=later`), else nothing. "Saved for later" is the one
word for that state on home, order and proposal. "Ready around" shows only while a run waits for its Start or runs; a
shipped order says Shipped once. Team rows use plain words: not started, to do, working, waiting, in review, done, won't
do. `order.html?state=gone`: an order that does not exist leads back to Factory, with no Try again; an address that never
existed says "This page does not exist". Try again stays where trying again can help, with Back to Factory beside it.

## Only an idea (23 Dec, ORCH-5055)
`order.html?state=idea` ("Only an idea"): an order in Draft shows one column with where it stands, your idea (version 1,
your own words) and only the sections that hold something. One line names the rest: "Stages, time and budget, team,
changes, activity and pauses show here once the draft is there." With the draft ready, Drafts takes the place of Your idea
and the line ends "once the run is planned." From Running on, every section shows as before.

## The start of an order and the draft (28 Dec, ORCH-6599)
The question that starts an order is a short list: Takes, Goal, Done when, Asks you, Not included, Unsure. "Goes to
another workspace" stands there too when a task is handed over, with every file. Tasks, team, time limit and what goes live
are behind "The whole plan". Start is filled, Edit and Not now beside it, "Something else…" and Discard quiet under them
(kit: `QuestionCard` with `facts`, shown in the gallery). A draft opens as a normal page (kit: `FileViewer.renderMd`), never
with its raw marks.

## A stop as a short list, and what should change (31 Dec, ORCH-6916)
The question of a stop is a short list too: what is decided, "This cannot be undone." in amber when that is so, then one
line each for Ship it, Undo, Checked, Not checked and Changed during run. Several things to decide stand in a Decide row
under "Put it live?" or "Check at <step>". Send back opens the field "What should change? You can leave it empty."; its
Send back sends the answer, and the helper gets the words. A text that cannot be cut for sure is shown whole. Drawn in
the kit's `demo.html` (`QuestionCard` with `facts.warn`, `facts.asks` and `option.ask`).
