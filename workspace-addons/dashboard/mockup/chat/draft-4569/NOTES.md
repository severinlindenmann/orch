# ORCH-4569: Chat with your helpers like ChatGPT (five drafts; the owner picked E, round 4 makes E the full chat)

Owner's words (19 Dec 2026): "add a chat function like any other provider has in web like chatgpt etc.. a similar
interface. maybe combined with live, make me some visuell drafts, the idea is a user can easly direcltx chat with his
agents, and always also has the option to create a space / ticket from it or epics from it, but the user maybe jsut
comes and ask some simple things, or some stuff maybe dont even need to be a ticket, it must be really intiutivie easy
to use clear ux ui, recherche web about best practices, it must be so easy everone can use it"

Start at `index.html`. Each draft has the same four screens: `x-start.html` (empty chat with starters),
`x-quick.html` (a quick question, no ticket), `x-ticket.html` (a chat becomes a ticket in one click),
`x-space.html` (bigger work becomes a space with tickets, or one epic with sub-tickets). E also has `e-error.html`
(the helper did not answer, Try again) and `e-offline.html`.

- **E · The mix (PICKED; round 4 below)**: A's start and list of chats, C's card in the chat with B's list of steps, a
  "Make a ticket" button always in the message box (it opens that same card), one slim line above the box while a
  helper works ("Helper is working on ORCH-612 · Step 2 of 3 · Stop", with a thin bar), a "Needs you" card in the
  chat that one click answers. On the phone the card shows its title and buttons together (no intro line, short
  facts, steps folded). Offline: the waiting message has Edit and Remove.
- **A · Ask anything**: one big box in the middle, your chats by day on the left (a chat that became a ticket carries
  its key), quiet buttons under an answer. In an epic the line above the box names the sub-ticket the helper is on
  (ORCH-614); the epic says "1 of 4 working".
- **B · Chat and Live together**: the chat on the left, Live on the right. The proposal is a card in the chat; Live
  shows only work that runs, with Stop next to it. On a phone there is no Live panel: one status line with Stop
  above the message box.
- **C · orch suggests, you decide**: today's Chat page; orch puts one card into the chat when it turns into work.
  "Make a ticket" next to Add files and the three dots open that same card. The list shows chats by their title
  with who answers underneath ("Helper", "Sales workspace"). On the phone the card spans the whole column.
- **D · Chat on every page (marked "Later")**: a Chat button at the bottom right opens a slim chat. From 1520 px it
  stands beside the page (the page is narrower); below that it lies over the page like the master's side panel (the
  page keeps its size under the scrim, nothing is scaled); on the phone it is the whole screen. While it lies over
  the page the page is inert, Tab stays in the chat, Escape closes it and focus goes back to the Chat button. It is
  not the browser's own modal dialog, because that would also lock the draft bar on top (draft chrome, not product).

## Round 4: E is the full chat (A to D stay as the record)

New screens, all in E: `e-files.html` (5 · Files), `e-answer.html` (6 · Long answer), `e-command.html`
(7 · A command), `e-terminal.html` (8 · Terminal). The six older E screens got the same message box, rich text
and message actions.

- **Files.** Drag files over the chat: "Drop files to add them". Added files are chips above the box (small picture
  or kind, size, ×, a bar while it uploads); a pasted picture becomes a chip too. The helper hands files back in
  the chat: picture, sound with player, video with poster, PDF with its first page, a document (rendered, folded
  after about twelve lines, "Show all"), a table, a text file. One click opens any of them big; Escape closes and
  focus goes back to the file. A preview that is new shows the loading look first.
- **Rich answers.** Headings, lists, bold, links, a table, a quote, code with its language and Copy. An older long
  answer is folded ("Show the whole answer · 1 min to read"); the newest never is. Copy copies the text as written.
- **A command the helper needs.** The OK card: "Helper asks to run a command", why, the command, Allow once /
  Don't allow / Open terminal. Allow once: what it prints comes line by line in a dark block in the chat (last 8
  lines, "Show all 12 lines", "Open terminal"), ending "Done in 3 s" or a red "Failed, exit 1" with Try again.
  Don't allow: "Not allowed. The helper goes on without it." A sign-in only you can do is the master's command card
  (Copy, Run in terminal: it types the command into your terminal, you press Enter).
- **A command you run.** "+" in the box: Add files, Make a ticket, Run a command. Command mode: "$", mono, the
  button says Run, Escape (or "Back to the chat") leaves. What it printed shows in the same block. No typed words.
- **Terminal beside the chat.** Opens from the three dots, the OK card and under any command block. A split with
  a line you can drag (or move with the arrow keys), × closes, the chat stays usable. Under 1520 px the list of
  chats folds away (one button brings it back; the terminal keeps its width and the chat's top line drops the
  title). On a phone it is the whole screen with "Back to chat".
- **Actions on a message.** On hover or focus (three dots on a phone): yours Copy and "Edit and send again" (the
  text goes back into the box; sending replaces the message and what came after), the helper's Copy and Try again.
  The newest answer keeps its actions in view.
- **The box.** Grows to eight lines, then scrolls; Shift+Enter is a new line; Send turns into Stop while the helper
  writes or a command runs; a soft glow while you type; it floats over the chat with a fade.
- **Feel.** One reading column (744 px) in the middle, more air between messages, the top line gets a hairline
  once you scroll. Motion: previews fade in, the command block and the terminal come by transform and opacity only
  (the terminal slides in from the right with `--ease-move`), reduce motion shows the end states.
- Round-3 nits fixed: "Keep chatting" stays on the buttons' line at 1280; the phone card shows the ticket icon once.

Master parts used as they are (no copies): `UI.result` and its big overlay (results.js), `FileViewer.renderMd`,
`UI.composer` (layout box: chips, progress, paste, drop), `UI.runCard`, the OK card look (`.live-ask`, `.live-ok-t`,
`.live-ok-cmd`), the `.term` block, `UI.term` with xterm, `UI.paneSplit`, `.msg-fold`, `UI.statusIcon`, overlay.js.

Looks built in `draft.css` because the master has no such state yet (for the build ticket to move into the master):
- the row of actions under a message (hover, focus, three dots on a phone);
- a code block's top line with the language and Copy; a table that scrolls sideways inside an answer;
- the foot of a command block in the chat (state, Try again, Show all, Open terminal) and its "last 8 lines" height;
- the "+" menu in the box, command mode ("$", the hint line, Run), the "changing your message" line;
- the terminal as a full-screen sheet on a phone; the terminal pane's head and the slide-in;
- the box floating with a fade and the focus glow; the chat list folded beside the terminal;
- the OK card inside a chat (the master styles it only inside a Live pane, so the draft wraps it in that pane's body);
- an uploading chip: the master drops the size under the small picture, here it stays under the name.

Different from the brief, and why:
- The big preview is the master's result overlay, not `FileViewer.open`: the file viewer reads from the server
  (`/api/file`) and a static draft has none. The overlay shows the same kinds; the build should decide which one.
- The upload bar is acted (a slowed file read); `?files=1` holds one chip at 61 %.
- The terminal shows a fixed picture of a session (52 columns), it does not run anything.

More addresses for pictures: `?files=1`, `?drop=1`, `?viewer=<picture|video|audio|pdf|csv|txt|md>`, `?open=1`,
`?mode=command`, `?typed=<command>`, `?term=1`, `?term=own`, `e-command.html?done=running|done|failed|denied`.

Open for the build ticket: which commands may run from the chat and who may allow them; whether "Allow once" can
become "always for this ticket"; where a command you run yourself runs (which folder, which rights); size limits and
a file that fails to upload; whether Try again keeps the old answer.

The same in every draft (round 3, after the third challenge):
- One way to make a ticket: every entry opens the same filled-in card, and only the card's buttons make or start
  anything: "Make ticket and start", "Only make it" ("Ticket ORCH-612 made. Start it when you like." with Start),
  "Make it bigger", "Keep chatting".
- "Ticket ORCH-612 made. The chat goes on in the ticket." is said once. Undo shows until the first step is done.
- Stop really stops: line, ticket card and list chip say "Stopped", "Go on" takes it up again.
- The dot follows the state (master dots: live, you, idle). An answer keeps the choice ("You answered: to me first.").
- ORCH-612 has three steps; a waiting ticket says "Next"; "Helper ▾" picks who answers; Send is dimmed while the box
  is empty; no Enter hint on a phone; a space or an epic is always proposed first.

How it is built: tokens and master components only; the new looks are in the one `draft.css`, every rule under
`.d4569`. `draft.js` switches a page's parts by `data-when` (none, only, ticket, going, needs, answered, space,
space2, epic, epic2, undone, kept, added). Stop is a switch on top: `data-run` parts show while the helper works,
`data-halt` parts while it is stopped. After a click the page moves on by itself (ticket: step 1, after 5 s step 2,
in B and E then the question).
For pictures: `?done=1` (after the click), `?done=<state>`, `?stopped=1`, `?as=epic`, `?session=survey` (B),
`?menu=1` (C, the three dots open), `?closed=1` (D, only the button), `?still=1` (no motion), `?copyfail=1`,
`?play=1` (what "Play again" does: plays the screen from the top and presses the main button).

Motion, master durations and curves only, transform and opacity only:
- Only what is NEW moves. A page that opens simply shows its chat. A message you send rises in, the helper thinks
  (three dots, 0.3 s), the answer is written word by word with a soft cursor, Send is Stop meanwhile.
- A card comes in at its final size (8 px rise and fade, `d4569-grow`); the proposal turns into the ticket card by
  sliding its title from the old place (measured once) while the rest fades in and the key pops; the result line
  slides in; the list chip gets the master's `row-new`.
- The step count cross-fades; the bar fills with `scaleX` in 150 ms (DESIGN.md: Progress). Rows of a space come with
  their card: DESIGN.md says "Add a row: no stagger", so the 40 ms stagger of round 2b is gone.
- The Needs-you card uses the master's `needs-in` and one pulse. Copy says "Copied" for 1.5 s.
- The chat follows the newest line only while the reader is within 80 px of the end; higher up it stays and shows
  the "New below" pill (master `new-pill` motion).
- Reduce motion is asked again whenever it changes: a switch in the middle finishes everything at once.

For a screen reader: the chat is `aria-busy` while an answer is written and the words are hidden until the answer
is whole, so it is read once. After making, focus is on Undo. A control that goes away hands its focus to what took
its place (Stop to Go on), else to the result line, else to the message box.

Things to know:
- The master's `[data-copy]` copies the page link, so a message's Copy button uses `data-say` here. Copy tries the
  clipboard, then the old copy command, and says "Could not copy" when both refuse.
- The Chat page sheet makes every button and link in a chat 44 px high; link chips are set back to their own height.
- Nothing is saved and no helper answers: a sent message gets one line that says so.
- Not answered by these drafts (third challenge, for the build ticket): what a run costs, who else sees a chat and
  how long it is kept, a helper that is busy, a file that fails to attach, notifications.
- `scripts/check_style.py` names `draft.css` as a new file until it is on the list in
  `brand/tests/style_allowlist.json` (0 hex colours, 0 style blocks); that list is for the build pull request.

## Round 5: E after the two challenges (only E changed)

Where this differs from the round 4 notes above, this section counts.

1. **One place to say yes.** The card in the chat is the only place to answer (Allow once / Don't allow). The bar
   above the box is gone; when the card is scrolled out of view one pill, "Go to the question", leads back to it
   with the focus on Allow once. The terminal says "Waiting for your OK in the chat" and has no answer keys.
   Every fold says "Show all" / "Show less".
2. **A command and its terminal belong together.** Every command is its own run (who asked, where, what it printed,
   how far it is). "Open terminal" under a block opens the terminal of that run and shows its state: waiting,
   running, done, failed, stopped, not allowed. The helper's terminal is for looking ("You watch · you answer in
   the chat"); a command you ran and the sign-in open "Your terminal". Lines break between words at the width the
   terminal has; the phone sheet uses the body text size. Escape closes the terminal beside the chat (not while you
   write) and the focus goes back to where you opened it.
3. **Sign-in.** One card: "One step needs you", one main button "Sign in to GitHub" (opens the sign-in in your
   terminal), "Not now", the command under "Details". When it is through, the card and the terminal both say so.
   A failed command says why in plain words ("No message arrived within 30 seconds") with "Send another test"; the
   helper's answer explains it.
4. **Answers in full.** No answer is folded, ever. Only a very long file (40 lines or more: `export-check.txt`, 45
   lines) shows its first 12 whole lines with "Show all"; what is not shown is not in the page. A long answer that
   is being written starts at its top and stays there.
5. **Command mode keeps its own text.** The chat text and the command text are two drafts; switching never turns
   one into the other. The line above the field says "Runs in ~/work/website · Enter runs it"; the box's own key
   hint is hidden in command mode.
6. **Less on screen.** Actions on hover or focus, always on the newest answer; on a phone Copy is simply there on
   the newest answer. No Try again on a waiting question. The key hint shows only in the focused, empty box.
   "Make a ticket" is in one place, the + menu. The empty box is one line high on a phone. The OK card has a calm
   surface with the accent on its border.
7. **Previews.** The big preview lies over the whole page with a dim backdrop, a picture or video at its own size;
   a click beside it closes it. A video shows its poster with Play, a slider and the time under the frame. On a
   phone a file is a row as wide as the chat. Download hands over exactly the shown text (a table, a text, a
   document) under the shown name. Files you send become the same previews and open big. `?files=1` has one file
   that could not be added, with Try again and × (Remove). The loading look shows only while a picture is really
   on its way. Fixed: "Here is the picture…", the line count said once, a document wears the file icon.
8. **1280 with the terminal.** The chat keeps about 560 px (the line cannot be dragged past it); the list of
   chats lies over the chat (button in the top line; ×, Escape or a click beside it puts it away).
9. **Correctness.** "Edit and send again" replaces the message and the answers after it; a ticket that was made
   and a command with what it printed stay. Every run that can be stopped is its own: Stop in the box stops what is
   written or run now (a stopped command says "Stopped" with "Send the test again", the page state follows), a
   ticket's Stop and Undo stop only what the ticket started; nothing stays busy. Progress is one short status line
   for a reader (`[data-progress]`), the chat itself is no longer marked busy in E. Escape closes the three dots of
   a message. An answer is laid out whole from the first frame and only becomes visible piece by piece, so nothing
   moves. Reduce motion skips the upload and preview waits.
10. **Sample.** "Tuesday or Thursday" now compares the two days (61 of 100 against 48 of 100).
11. **Empty states.** `e-start.html?first=1`: no chats yet, one first step ("What can you do for me?" fills the
    box). Search in the list of chats filters by name; "No chats found for …" with "Show all chats".

New addresses for pictures: `e-start.html?first=1`, `e-quick.html?q=<words>`, `e-command.html?done=stopped`,
`e-terminal.html?done=failed|denied`, `e-terminal.html?list=1`. `?open=1` is gone.

New looks in `draft.css` (for the build ticket to move into the master): the "Go to the question" pill; the sign-in
card's Details; "Show all" under a long file; a video's own row of controls; the big preview's backdrop and
natural size; the failed chip's Try again; the list of chats as an overlay; the smallest width of the chat pane.

Worked around in the draft because the master has no such option yet (the build should add it to the master
instead): the pane split has no smallest width and no way to set its sizes (the draft lays the split again at the
real widths); the big preview does not close on a click beside it; the result widget's download cannot hand over
its own text; the composer's "Try again" on a failed file is an unstyled button; the terminal's watch-only line
names a setting ("typing is off in Settings") where here the answer is given in the chat.

Challenge points not done, and why:
- Moving the draft's looks into the master now; hiding command mode behind a setting; a table of who may allow
  which command: dismissed by the lead (the first is for the build ticket, the other two are product decisions).
- The height of the draft bar on top and the sample ticket numbers: the bar is draft chrome and goes away in the
  product; the numbers are sample data.
- "No Stop, no edit, no jump to the newest message": all three are there since rounds 3 and 4.
- An empty state for "no helper set up": not in the round 5 brief; left for the build ticket.
- The sign-in in the browser instead of the terminal: the brief asks for the terminal.
- One shared builder for the command block and the master's command card: the master does not export its output
  block; a point for the build ticket.

Left open: in the real product a terminal shows what the program prints, so "Waiting for your OK in the chat" needs
the helper tool to hold its own question back (or orch to answer it from the card); the own terminal here only
shows what you type; a video's slider and time are the draft's own controls (keyboard works, no captions menu); the
uploading chip can scroll out of view on a phone when four files are added.
