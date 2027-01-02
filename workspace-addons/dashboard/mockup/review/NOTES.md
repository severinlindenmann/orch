# Review (15 Nov 2026)

- `review.html` is the Review page of the dashboard (`#review`, product: `web/pages/review.js` + the kit's `review.js`): heading "Review" with
  the count, the deck, and the "All cards" list beside it (hidden below 1440 px since ORCH-172, so the card gets the page width at 1280). Same demo cards as the approved draft
  (`proposals/swipe-review/`, left untouched).
- Reached from Home: "Review all" in the needs-you block (`home/home.html`). It is not in the sidebar.
- The topbar "New ticket" is an outline button here; the answer is the primary action.
- Waiting / Answered switch above the deck as in the product (kit `UI.reviewPage`). 17 Nov (ORCH-172): Answered shows the master's
  `UI.answerRecord`: ticket key and title (a link) on every card, the question as title when the card has none, tiles about
  344x216 (twice the old 172x108), a click or Enter on a tile opens it large (`UI.reviewViewer`: fits the width, tall
  pictures scroll, words in full in short lines, arrows go to the other tiles). No empty "Reviewed" tile. The waiting
  card's question text keeps lines of at most 75 characters.
- No Decisions tab: the ticket page shows card answers under its questions ("Earlier answers"), with "What applies now" on top: `../ticket/ticket-answers.html`.
- No extra chip on a card: an answer is a plain click.
- 16 Nov (ORCH-65): cards carry the whole question text, a marked suggestion ("Suggested: Build it" on the card and under
  the button; "Suggested" on an option), a Today tile beside the options of a choice, the helper's links in the footer
  (Mockup, Issue …), pictures that fit their pane on a dark ground with a zoom button per side, and sets
  ("Home look") in the All cards list with "n of m waiting".
- No swipe (owner 16 Nov): the card does not move with the finger or mouse and does not fly away; answers are the
  buttons and the arrow keys, the answered card fades.
- 16 Nov (ORCH-110): a choice whose options have no pictures (a plain question) shows plain option rows with the whole
  title and its description: no dark frame, no empty picture box, no zoom, and the letter chip only for short ids (A, B).
- 16 Nov (ORCH-77): "Accepted for you" card under "All cards" (the Reviewer's Done-for-you tickets of today): ticket link, the why line, a Send back button that asks for a short note, or "Sent back". Hidden when nothing was accepted. It stays on a phone width (below the deck) while the All cards aside hides. Settings > General has the switch "Accept small finished work for me".
- 17 Nov (ORCH-79): Settings > General has the switch "Put new versions live without my click" under "Accept small finished work for me" (off by default; only the owner turns it on). On: a release Merge card with every check green merges by itself and the card shows as answered by the release keeper.
- 17 Nov (ORCH-183, persona test): Send back on a Test results card opens the "What should change?" box (it never goes
  out without words) and the separate Comment button is left out there; an answer waits 6 s before it is saved, so
  Undo takes it back for real (after that Undo is off and the toast says it is already saved); the "What was done"
  box is as tall as its words, with the result's own pictures, pages and PDFs as tiles under it; the card gives up
  height so the answers and Later stay on screen at 1440x900 and 390x844; "Done when is not fully covered" says what
  to do; a Factory proposal shows its title, goal and time like Home.
- 17 Nov (ORCH-183, owner choice B): a Factory start on Review has Home's buttons Not now, Change it, Start (Start last), all
  outlined, in place of the three answers; the arrow keys do not answer it.
- 17 Nov (ORCH-294): picture tiles of a card (Home row, ticket page, Answered) fill the row: Before and After, or A and B, side by side, each at least 320 px wide and 216-360 px tall (kit `.decision-shown` / `.decision-shot`, no page CSS). A card alone on Home shows all its pictures; a set shows the proposal of each card. A long "why" line on the ticket page folds to three lines with Show more / Show less (kit `UI.moreText`). Click or Enter still opens a picture large; every row names its ticket key. UX checklist at 1280, 1920 and 390 run in the PR.
- 18 Nov (ORCH-295, owner choice A): after Send back the ticket says "Changes asked" (in place of Ready) until the task made from the person's words is done or set aside; Undo never leaves it behind. The Comment sheet has a second button, "Add note", between Cancel and Send back: it saves the words on the ticket (queued to its helper), answers nothing, keeps the card on top and the work running; Send back stays the one that asks for changes. Shown only when the page can save notes (`api.note`).
- 18 Nov (ORCH-420, walk with ten example cards at 1280x800, 1920x1080 and 390x844): toasts sit top right while the
  answer buttons are on screen (before: the "Later" and answer toasts covered Looks good / Send it); a toast names the
  card in at most 60 characters with one end mark ("Later: Which restaurant? It stays at the end."); on a screen up
  to 900 px tall the file tiles are 112x64 so the words box keeps its room; a words box with more below ends in a soft
  edge (it scrolls) instead of a half-cut line; "All cards" puts no heading over a set of one card of its own ticket;
  the subtitle counts the cards when the needs-you number is 0 (a card put off on Home), so it never says "Nothing
  waits" above a Waiting tab with cards. `orch check done` keeps every `--file` (before: only the last).
- 18 Nov (ORCH-421, owner review of the ORCH-420 walk): what just happened ("Moved to the end: Spring sale email",
  "Looks good: PIL-8", "Back: …") is one line in the deck's top row next to its Undo for six seconds, never a floating
  box (before: the toast cut the title mid-word, took four lines and sat in the header corner); a title over 48
  characters goes by its ticket key, never cut mid-word; on a narrow deck the line takes the progress bar's place. A
  card with no picture (plain answers, a short question) is as tall as its words, so the answers sit right under two
  short options (before: about 650 px with an empty block at 1920). A result with more than 6 files shows 5 tiles and
  a "+N more files" tile that shows the rest in place (before: the 7th and later were dropped without a word; the card
  now carries up to 24).
- 18 Nov (ORCH-421 round 3, owner review): pictures hug their own shape, with the card's colour beside them, never a
  black band (single picture, Before/After, option pictures). On a narrow deck (phone) the card is as tall as all it
  holds and the page scrolls: the whole title and the whole summary are always readable (no "…", no words box that
  cuts a line); the answers and Later stay pinned at the bottom above the tab bar; files wrap into rows so "+N more"
  is in sight; the summary line is 16 px and clear of the "Make bigger" button.
- 18 Nov (ORCH-477, owner pick B "List and ticks"): the "All cards" list stands on the left at every desk width (before:
  it folded away below 1440, so at 1280 it was gone) with a tick per card and per option of a choice with pictures;
  tick two to see them side by side, each with its own answers (only the suggested answer is filled); Close or Esc goes
  back to one card. A result's files open large inside the page with ← → and "Open in new tab" in the viewer (before:
  a new tab); a PDF tile shows its first page (before: a file icon). Every card is as tall as what it holds at 1280, 1920
  and 390 (before: a fixed frame, half empty at 1920), and the answers are one bar pinned to the bottom of the screen
  with the "If you approve" line in it, so nothing hides under it. A phone opens on the first card with "All cards · 1
  of N" and ← → above it; the list with its ticks is one tap away; Compare shows one side at a time with a switch that
  names both. The draft folder of that round (draft-orch-477) is gone; its pictures are in assets/.
- 18 Nov round 2 (ORCH-477, owner sent back: "a nicer feeling, the bar left looks better, sizes and text lengths fit";
  Codex challenge in the ticket): the "All cards" list is calmer and is the kit's own (deck.drawList): no tick on every
  row (before: a box beside every card and option), a row opens its card, and one "Compare" button in its header turns
  on the ticks (at most two; Compare opens them side by side, Cancel or Close ends it). Group header = the ticket name,
  the count only when more than one waits (before: "1 of 1 waiting" everywhere), no header that repeats a lone card's
  title; rows with icon, two-line title and the deadline under it (amber within a day); the current card tinted with a
  mint left edge (before: a "Now" pill); 260 px at 1280, 300 px at 1920, it scrolls by itself under the header. The deck
  has no green frame (only real keyboard focus shows the ring) and the "All" button is gone where the list shows. A card
  reads in one 760 px column (centred with its tabs at 1920): title first, then type · deadline · ticket key (no time
  stamp), the "What was done" box on the raised surface (before: black), files in equal boxes that never crop (2
  columns, 3 at 1920, 1 on a phone). One answer bar everywhere: "If you approve" over Later (left) and the answers
  (right), only the suggested answer filled (before: Looks good always filled). The menu badge, the tab bar, the heading
  and the Waiting tab read one number. Stress cards (x1-x8): a 2-word title, a 114-character title, an unbroken web
  address, one line and 15 paragraphs, 0/1/2/12 files with a wide banner, a tall phone picture and a tiny icon, a
  choice of 2 and of 6, a question with no detail text.
- 23 Nov (ORCH-865, words by the manager for the owner after a picture challenge): a sign-in card (class login) gets
  Run it now when orch has a login check for it and tmux runs: the click opens the plain terminal in the live layer with
  the sign-in program started there (no shell), titled "Sign-in"; on a phone full screen (Leave full screen goes back).
  The card then says "Finish the sign-in on the right: press Enter and follow the steps. This card closes by itself when
  you are done." with Show sign-in under it; no Changes row, no toast. While the person cannot type there yet:
  "Turn on typing to sign in here" with a switch (only their click turns it on). Otherwise Copy only, as before.
  The review mockup shows it as the second card (r1b).
- 19 Nov (ORCH-848, owner picked draft A): a "Run it now" card (kind run, `UI.runCard` in the master): the question stays the
  title; the command sits in the copy box with Copy and Run it now on its line (filled on Review, outlined on Home and the
  ticket page); what it printed unfolds under it with "I ran it · You ran it at 14:32"; a command that is not orch's own
  asks once more in a strip with one way out (Cancel, the other answer is hidden meanwhile); a sign-in or copy-only
  command has Copy only; the phone runs only orch's own commands. The review mockup shows one run card first (Run it
  now answers after 1.2 s). The draft folder `draft-848/` stays as it was.
- 18 Nov (ORCH-425): an "Auto Reviewer" card on top of the rail with two switches that save at once: "Check finished work"
  (workflow.auto_reviewer) and "Away for the night" (workflow.away). Hidden in a read-only copy. "Accepted for you" now lists every
  decision of the Reviewer, the Auto Reviewer and Away mode with who and what ("Auto Reviewer · Accepted", "Away mode · Answered",
  "Auto Reviewer · Sent back to the helper"), the why line, and Undo while it can still be undone (then "Undone").
- 24 Nov (ORCH-1798, owner): the Auto Reviewer card shows only while one of its switches is on; both are off by default
  and are turned on in Settings > General (same rows there). Plain words for any workspace, and a last line: "Each
  verdict shows in the ticket's history, and you can undo it under What the Reviewer did on Review." The list of what always
  waits for the person stays fixed (no editable list, R4.4). The mockup shows it turned on.

- 19 Dec (ORCH-4564, owner): the Auto Reviewer card is gone from the rail; the page top shows one small button "Auto Review: On" (green dot) or "Auto Review: Off", always (not in a read-only copy), and a click opens the same three switches and the note in place (master `.state-menu`). Settings keeps its own card.
- ORCH-1741: no Check card while the merge queue holds the ticket's pull request; one line "N wait to be merged · longest 19 h" under All cards (ORCH-5734, ORCH-4920: the same words as on Home). One card per ticket (see home/NOTES.md).
- 24 Nov (ORCH-1835, owner picked "one card, honest name"): the rail card "Accepted for you" is now "What the Reviewer did".
  It lists accepts, send-backs and answers of the Reviewer, the Auto Reviewer and Away mode; each row still says
  Accepted, Sent back to the helper or Answered.

## Factory draft ready (18 Nov 2026, ORCH-479)

- A Factory draft that is ready for Plan the run is a card in the stack (group "Factory", kind Draft): its title, "Read
  the draft, then plan the run or ask for changes.", the link Read draft, and the buttons Ask for changes (opens the
  comment sheet; the words go to the helper as "Change the draft: …") and Plan the run. A Factory proposal card has
  the link Read proposal. Drawn on Home (`home.html?draft=1`); the product draws the card with the kit deck as is.

## Ticket beside the deck (24 Nov 2026, ORCH-1804, draft for the owner's pick)

- Every card has "Open ticket" (outline, in the card's footer; in place of a stuck card's plain "Open"). It shows the card's
  ticket in a panel on the left, in place of All cards, while the card and its answers stay on the right (`?ticket=1` in
  the mockup, `#review?ticket=<id>` in the product). The panel is the ticket page itself in one column, scrolls by itself,
  has "Open full page" and Close, and follows the card on screen. Its filled buttons read as outline: the card's answer
  stays the one filled button. A phone shows the panel in the card's place; Close or Back brings the card back.

## One plain question in one tap (24 Nov 2026, ORCH-1847)

- `review.html?one=1`: one plain, reversible question (orch's `one_tap`: two to four short answers, no card, no add-on
  kind, no spending, sending outside, starting, merging, deleting or keys) shows the question, its ticket and the named
  answers first. A tap on Thursday records the ticket answer once ("Answered Thursday: DT-70", Undo while it is held);
  no Pick one, no count, bar, "1 of 1" or All cards list for one card. Comment, None of these and Later stay; Enter on a
  focused answer answers it. Many cards keep the count, bar, "1 of N" and All cards.


## Visual polish (25 Nov 2026, ORCH-2094)

- The mockup draws the page as the product does: the rail first (`stack review-rail`: Auto Reviewer, All cards, What the
  Reviewer did), then `review-main` (tabs, deck, answered); All cards is the kit's own list (`deck.drawList`).
- The card lines up with the heading and the tabs, and has 24 px inside every edge. A rail with nothing to show (one card,
  no Auto Reviewer, nothing the Reviewer did) is hidden and the card column starts at the page edge.
- One card says "1 thing waits on you." (no "most urgent first").
- `review.html?empty=1`: nothing waits. The master empty page (`UI.pageEmpty`, D4) "You're up to date" sits in the card column with one next
  step, See answers; the heading line keeps "Nothing waits for you." so no sentence shows twice.

## Nothing to review (25 Nov 2026, ORCH-2024)

`review.html?empty=1` is the product's empty Review page: subtitle "Nothing waits for you.", the Waiting / Answered
switch with no count, and the master empty state ("Nothing waits for you" / "New cards appear here when a helper needs
you."). With nothing in the rail (no cards, no Auto Reviewer, nothing the Reviewer did) the page is one column: the
switch lines up with the heading and the empty state sits in the card's 760 px column under it (before: an empty left
column pushed both to the right). Master rule in `widgets.css`, no page CSS.

## One card alone (25 Nov 2026, ORCH-2113)

`review.html?one=1` uses the product's layout too: one card alone draws no All cards list, so with nothing else in the
rail the page is one column; the switch and the card line up with the heading (before: an empty left column pushed
both to the right at 1280 to 1920). Two or more cards show the list in the left column as before. Same master rule in
`widgets.css` as ORCH-2024, no longer tied to the empty state.
- 26 Nov (ORCH-2182, Focused review A): `review.html?decide=1` shows the decision-first card (kit deck option
  `decisionFirst`, product switch `orch config set workflow.decision_first on`): "You decide:" the question, "If you
  wait:" (`orch ask --if-wait`), one "What matters" box with up to 4 facts (`--fact`), the answers in the bar, and the
  card's links and Open ticket in one More menu. Empty fields are left out; with the switch off the card is as before.
  The run card "Turn on the Reviewer's second look?" carries both fields.
- 26 Nov (ORCH-2183, Focused review B): with `?decide=1` the run card also shows what the person said, one line under
  "What matters": "You said on 21 Nov: “…” · open" (open = the ticket beside the card). orch copies the words from a
  stable reference the helper names (`orch ask --said m_…|history:<time>|rules:<line>`): "You said" for your chat line,
  "You wrote" for your comment, "<name> wrote", "Team rule, <day>:" for `.orch/ask-when.md`. When the words or the
  ticket's goal changed after the quote: "This may be out of date"; words taken away or changed are not shown, and the
  card has no filled answer (it asks again).
- 26 Nov (ORCH-2184, Focused review C): with `?decide=1` and more than 5 cards, three tiles sit over the deck: "Pick
  where to start", Quick look / Short decision / Take your time (kit `UI.attentionTiles`, each card's group from
  `orch review list` `attention`). A tile counts its cards, says how many hold up work, and the tile with the next
  deadline (`orch ask --due`) says "Next deadline: <card> · <time>"; an empty one says "Nothing waits here". A tile
  starts a round of up to 5 (the All cards list shows only those); the bar names the group with "Back to the start"
  and the keys line. Keys: 1 2 3 the answers (digits on the buttons), J next card, K card before, M More, U undo, Esc
  back to the start. The round ends on "What you decided", "Still waiting: …", "Next N in <group>" and "Back to the
  start". Motion: the kit's page enter (`orch.enter`) for the tiles, a new card and the round's end. No minutes.
- 26 Nov (ORCH-2186, Focused review E): with `?decide=1` the card "Which content ideas should the helper work out?"
  (Take your time) is an ideas card (`orch ask --idea`, 2 to 12): one row per idea with Keep / Later / No (a second tap
  takes it back), "Ideas you do not sort stay here for later." under them, and Save in the bar ("Save, N left for
  later" when some stay; nothing sorted: "Sort at least one idea, then save."). The answer reads "2 kept, 1 no, 2 for
  later"; orch asks the rest again as a smaller card that never holds up the ticket. Switch off: the ideas are a plain
  list with Looks good (keeps them all).

- 26 Nov (ORCH-2173 merge repair): Test results retains the master check icon for both the current `test_results` card kind and older `check_result` data. No layout or wording change.
- 27 Nov (ORCH-2185, Focused review D): with `?decide=1`, the panel beside the card (`&ticket=<id>`) has the tabs
  Ticket / Chat / What the helper does in place of its "Ticket" heading ("Terminal" with `&term=1`: the plain
  terminal's typing setting is on), and "Open full page" is a small icon (on Chat it opens the whole chat). The card's
  More has "Ask about this" (opens Chat with "About: <the decision>" in the box) and "Watch the helper" (only while a
  helper with a live screen works on the ticket). `&tab=chat`, `&tab=helper` (the helper's screen, watching until Let
  me type), `&tab=helper&none=1` (no helper works on this now). Run it on a sign-in card shows the plain terminal in
  the helper tab beside the card; a phone keeps the live view. Words: owner, 26 Nov ("take the recommended").

- 22 Dec (ORCH-4896, owner picked A): a finished ticket is labelled **Result** and an ideas question **Ideas** (both were
  Document). A finished ticket asks "You decide: Is <ticket> done?" with what changed as the quiet line under it; it says
  tested only when a check ran. **Put it live** is the one name on the button, in the strip after the click and in
  Answered. "Kept exactly as you saw it." stands only on answers whose card showed a file or a picture. Undo leaves the
  strip when its time is over (after Later too), never greyed out.

## Gaps against the approved Review drafts (26 Nov 2026, ORCH-2316)

The Fable walk of PR #3204 compared the build with the owner's picks of 25 Nov (R2 A, R3 B, R4 A, R6 A, drafts in
`proposals/review-overhaul` on #3192). Now as drawn there: the list is **Needs you**, the sub line "N things need you.
M hold up work now.", the groups Holds up work now / Put it live / Try it yourself / Look at the result (Run it sits
with Try it yourself), and every row has a second line (why it waits · ticket). Old and new wording side by side is
**Changed words** and never zooms. A release says **Put it live** with **See the changes**. **Comment** is on every
card (results and Try it yourself too) and opens the comment box at once (ORCH-3443, owner 8 Dec: the pointing step
"Comment is on. Click a paragraph…" with Whole card and Done is gone; a spot on a picture is marked in the large
view). A question card has **Discard** in its foot beside Open ticket: it closes a question that no longer matters,
waits for Undo like an answer, and starts no helper. A finished result says "Everything you asked for is done and tested."
(since ORCH-4896 only when a check ran; else "All N steps are done, each with evidence.")
and folds the steps under "What the helper did: N steps, each with its evidence"; a part still open reads "You asked
for: … You got: …" on top.

## Required-check fix (27 Nov 2026, ORCH-2185)

The shared card links sit above the title through 480 px, including 390 px phones. The mockup uses the same
master rule as the product. This preserves the 24 px clearance from the pinned answer bar with Linux font wrapping.

## Owner's walk of 28 Nov 2026 (batch b302: W-036, W-042, O-04, O-05, O-06, CX-02, FX-04, W-003, W-039, W-040, W-043, FX-06, W-038)

`review.html` follows the product page (`pages/review.js`):

- **Order (W-036, O-04 D):** the card with its buttons, then the list, then one line "The Reviewer accepted N … for
  you today" with **Look**. Wide: the list stands beside the card and scrolls by itself. Narrow (a phone, or `?narrow=1`
  for the page beside the Focus panel): one column, the card first, the list after it in the same page scroll.
  "What the Reviewer did" is the first block of **Answered** (each entry with its reason, Send back and Undo), then
  "Closed without you" (W-043), then your own answers.
- **List (O-05 D, O-06 D):** "Needs you · N waiting", five compact rows, **Next five** / **All N** / **First five**. Cards
  that wait for one cause are one row ("3 · Pull request not merged") with **Open**, which lists them; no button answers
  several at once. Two or more waiting cards a helper asked with the same `--group` name are one such row under that name
  ("3 · Home look", ORCH-5058); a card alone in its set is a plain row. No Compare button and no ticks; a card with a before and an after still shows both.
- **Evidence and cost (W-040, CX-02):** a pull request card has one evidence line ("Pull request #31 · checks passed,
  not merged · passed … · looked at …") and **Open pull request**; a button that starts paid helper work says the
  ticket's estimate or "cost not known" (never a made-up number). A result's Send back says "sends your changes for a
  helper to work on" with the same cost words.
- **One number (W-003):** the heading reads the menu badge's number.
- **Waits to be merged (FX-04):** a pull request in the queue or whose checks only just passed has no card: the line
  "N wait to be merged · longest 40 min" under the list (ORCH-4920: the same line as on Home).
- **Paused (W-043):** `?paused=1` shows the one line on top with **Turn on**.
- **Open ticket (W-039):** nothing is pushed in above the card; "Also waiting for you" (`?screen=1`) is listed after it.

Still as before, waiting for the master (b301): a tile with 0 and the progress row before the first answer (W-038), the
card's links above its title under 481 px and the answer bar above both phone bars (W-042), one right edge for tiles,
progress row and card (FX-06), Compare in the kit's own phone list (O-06).

## Follow-up to the walk of 28 Nov (master rules)

- The markup has `review-main` before `review-rail` (W-036: Tab reaches the card first); the master stands the list on the
  left on a wide page, and `data-narrow` on `.review-layout` (set at phone width and with `?narrow=1`) is one column.
- The deck is made with `compare:false` (O-06): no Compare in the list beside it or in the phone's "Needs you" list.
- No progress row before the first answer, no tile for a group with 0 (`?decide=1`), one right edge for tiles, card and
  answer bar, and a phone card in the desk's reading order (W-038, FX-06, W-042): all from the master, nothing page-local.

## Improve round after the owner clicked the preview (28 Nov, ~18:40)

- **W-038, groups beside Waiting / Answered** (owner: "can we still add like Waiting / Answered (what is right now) and
  add something like Quick Look, Short Dec and Take Time as well"): one row `Waiting N · Quick look N · Short decision N ·
  Take your time N · Answered`, the product's names for the groups (ORCH-2184; "Take your time", not "Take time"). A
  group with 0 has no button. A click shows only that group's cards in the card and the list; Waiting, a second click or
  Esc shows all; the group's last answer ends on "What you decided" with "Next: <group>" and "All waiting". No tiles block
  over the card any more (the "Pick where to start" tiles of `?decide=1` are gone), so the card does not move down.

- **W-039, motion when something opens** (owner: "add some animation when open something"): the master's
  `orch.reveal` (DESIGN.md motion contract, gallery Motion "Open something"). Open ticket: the panel slides 16 px into
  the list's place and fades in (240 ms; from below on one column); Close or Esc takes it back the same way (120 ms)
  while the list fades back. A card the person opens (the next one, a row of the list), a panel tab, Waiting / Answered
  and a group come in with the kit's page motion (150 ms, 4 px). Never on load, refresh or a poll; nothing with reduced
  motion. In this mockup: open a card's ticket link and Close it.
- 4 Dec (ORCH-3005, docs/wording.md): one way to put a card off. A ticket's question card has no "Not now" in its foot any
  more; its one Later opens times only: Later today (back of the list, as the up key does), Tomorrow, Next Monday, In a
  week (the ticket is parked until then and the card leaves Review). Other cards keep the plain Later. Plain choices list
  the suggested one first, as Home and the ticket page do.
- 10 Dec (ORCH-3600, owner picked draft A on ORCH-3255): card r1c is a command orch did not check, run in a terminal on
  the card: the command with Copy, "Runs in", the helper's Changes and Undo lines, the terminal box ("Terminal on this
  page", "Waiting for your Enter"), Run in terminal and the decline button (orch's own word: Not now). After exit 0 the
  card says "I ran it · You ran it at 09:41 · what it printed is saved as evidence on DT-72 (never the password)".
- 16 Dec (ORCH-4241, owner picked draft 3 of ORCH-4233): a choice with words is rows; a tap on a row picks it (the round
  button on its right); a file opens with its own Open row and never picks; the question's own file (`orch ask --choose
  ... --file plan.md`) sits once above the options; columns only when every option is a picture. The big view of a
  choice shows one thing full height with tabs (the plan, A, ...), and in its foot the pick A/B/C, "Pick A" and "Use A";
  keys ← → move, A B C pick, Esc closes. Comment on a spot: no "Mark a spot" button; on a picture a tap drops a numbered
  dot and opens the comment field; never on words; zoom stays. Check: one row per Done-when part (You asked for / You
  got, proof chips); a part with no proof makes Keep working the filled button; no generic "ready for your check" line.
  Merge: the checks chip with its time, the exact version, the change as one Open row, Comment. Plan: the question, up to
  4 points, one "Good to know" line, the whole plan as one Open row. One word Open for every file. Suggested says why.
  Demo cards: c41 (choice with the plan), s1 and d7 (checks), m1 (merge), g3 (plan).
- 27 Dec (ORCH-6405, owner picked words A): a Merge card where GitHub may want the person's review says first in its
  box "Your click also approves this exact version on GitHub."; every other Merge card says nothing of it. A CI
  workflow card (m1) keeps its own sentence.
- 22 Dec (ORCH-4905, owner picked A): on a phone the card comes first. One row stands above it ("Review · 2 of 13 need
  you", ← →, and Undo while it works); the title, the tabs (Waiting, the groups, Answered) and Auto Review moved into the
  sheet the row opens, above the list. The row stands in every state: Answered, a group, one card, no card. From 721 px
  nothing changed. Kit `UI.reviewBar`; open this page at 390 px, also with `?one=1` and `?empty=1`.
- 17 Dec (ORCH-4328, plan A of ORCH-3588): a finished-work card of visual work shows its before picture first and the
  after picture of the same width right beside it in its files row, captioned "Before: ..." and "After: ...". Work moved on with
  no picture of the result has a red strip "No picture of the result" with the fixed reason (built in CI only / not
  visible yet), a red chip in the card, and suggests Keep working (kit `.swipe-left.bad`). Cards s2b and s2c.

- 17 Dec (ORCH-2408, owner said yes): the decision-first card is the default here and in the product
  (`workflow.decision_first` on by default; `orch config set workflow.decision_first off` brings the old card back).
  `review.html` shows it without a parameter; `?decide=0` shows the old card.
- 22 Dec (ORCH-4902, owner picked A): two or more finished results that orch suggests closing, with every step shown and
  no picture, are one card (`?results=1`): a row per ticket with what you got, Look (that one as its own card), One by
  one, Close all N with the usual Undo. No Comment on it. The numbers on the page count its tickets, so they stay the
  menu badge's. Every finished result's row on the left names its ticket, never the helper's last words.
- 22 Dec (ORCH-4904, owner picked B): two questions orch wrote itself are gone. **Answered** starts with "Done by itself":
  one line per thing orch did with its suggested answer (a release waits for a security fix, a Usage rule as you said it),
  its details, the ticket and one way back (Release anyway, Undo). The line under the list counts them ("orch did 2 things
  by itself. Look"). A release that still waits stays listed on later days; a way back that no longer works says why.
- 22 Dec (ORCH-4892, owner picked B): an option may be any length and its row shows it whole; the answer button and the
  Picked line name it only up to 24 characters, else they say "Use this answer" / "Picked this answer". Demo card: o4.
- 23 Dec (ORCH-5059, owner picked A): Review in one look. The line under each number names what waits (`UI.review.waitsLine`). The list and the
  deck go by what really waits: Work waits, Look at the result, Can wait (`orch/attention.py` `waits_of`, facts only:
  the asking ticket has an open step, another ticket waits on it, or orch holds a release). The sentence under Review
  reads "N answers get work moving again. K results to look at. The other M can wait." (only the parts that have a
  card; the numbers of the three tiles, ORCH-5716), and a wide page shows three numbers over the cards
  (kit `.stat-row`, `UI.stat`); a phone keeps the sentence alone. A row under Work waits says what it holds. In the
  product's list the cards of one ticket are one row with Open (each card keeps its own answer).
- 23 Dec (ORCH-5197, owner picked A on ORCH-5059): the questions of one ticket with the same words and the same answers
  are **one card**: a row each under What matters, one answer for all, or "Answer alone" on a row ("Answer all 4
  together" goes back). It is a row of its own in the list; the ticket's other cards stay one row with Open. Every number
  counts questions, so the menu badge, the sentence, the three numbers and the headings agree. Which questions join is
  a program's rule (`orch/jointcards.py`). Demo cards: j1 to j4 join, j5 and j6 are the ticket's other cards.
- 25 Dec (ORCH-5893): finished work whose pull request is not merged yet says so in the strip ("Pull request #12 is not
  merged yet") and **Later** wears Suggested; Close it stays, and its line says nobody looks after the merge then. Mark
  Done by hand, on one ticket or many, asks once in the window it already had for open sub-tickets. Demo card: d11.
- 25 Dec (ORCH-5833): a card with a click that acts (a merge, a command, a workspace to add) that came with files from
  another computer has a quiet line under its question: "This card came from another computer. It was not asked on this one."
  The same line is on the ticket page. Demo card: the change to the checks (ORCH-429).
- 27 Dec (ORCH-6431): the marked row is always the card on screen, so the folded row that holds it stands open. A page
  that misses changes for more than 30 seconds says since when, in one quiet line (`?old=1`).

## One chat (ORCH-4701)

- `review-along.html`: the panel shows the chat of the card's ticket. `review-chat.html`: Ask about this opens the same chat beside the card, and the panel steps aside.
- 2 Jan (ORCH-7015, owner picked "one per command"): every run card opens a terminal of its own ("Own terminal"), shared with
  no other card and closed when its command ends. The card follows the command in place: Waiting (Cancel), Running with the
  time (Stop), It worked with what it printed and Next card, Failed or Stopped (Run again, It worked anyway), closed before
  Enter ("Nothing was run."), interrupted ("Result unknown"). A card with no terminal here has Copy, I ran it and It did not
  work. Every state is in the kit's gallery (Run it now card).
