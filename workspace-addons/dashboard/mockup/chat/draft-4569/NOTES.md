# ORCH-4569: Chat with your helpers like ChatGPT (five drafts, nothing picked yet)

Owner's words (19 Dec 2026): "add a chat function like any other provider has in web like chatgpt etc.. a similar
interface. maybe combined with live, make me some visuell drafts, the idea is a user can easly direcltx chat with his
agents, and always also has the option to create a space / ticket from it or epics from it, but the user maybe jsut
comes and ask some simple things, or some stuff maybe dont even need to be a ticket, it must be really intiutivie easy
to use clear ux ui, recherche web about best practices, it must be so easy everone can use it"

Start at `index.html`. Each draft has the same four screens: `x-start.html` (empty chat with starters),
`x-quick.html` (a quick question, no ticket), `x-ticket.html` (a chat becomes a ticket in one click),
`x-space.html` (bigger work becomes a space with tickets, or one epic with sub-tickets). E also has `e-error.html`
(the helper did not answer, Try again) and `e-offline.html`.

- **E · The mix (recommended mix)**: A's start and list of chats, C's card in the chat with B's list of steps, a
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
