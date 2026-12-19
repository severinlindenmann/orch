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

- **E · The mix (recommended mix, round 2)**: A's start and list of chats, C's card in the chat with B's list of
  steps, a "Make a ticket" button always in the message box, one slim line above the box while a helper works
  ("Helper is working on ORCH-612 · Step 2 of 3 · Stop", with a thin bar), a "Needs you" card in the chat that one
  click answers, and "Make it bigger" for a space or an epic.
- **A · Ask anything**: one big box in the middle, your chats by day on the left (a chat that became a ticket carries
  its key), quiet buttons under an answer (Copy, Make a ticket); bigger work is proposed as a card first.
- **B · Chat and Live together**: the chat on the left, Live on the right. The proposal is a card in the chat; Live
  shows only work that runs (steps, Working, Needs you, each with its word). On a phone there is no Live panel and
  no tabs: one status line above the message box.
- **C · orch suggests, you decide**: today's Chat page; orch puts one card into the chat when it turns into work
  ("Make ticket and start", "Make it bigger", "Keep chatting", the steps folded); "Make a ticket" also sits next to
  Add files; one list of chats, a chip on those that became a ticket or a space.
- **D · Chat on every page**: a Chat button at the bottom right opens a slim chat beside the page you are on; the
  page makes room for it. The helper sees that page (Tickets: three tickets into one space; a ticket: answers about
  it, new work becomes a linked ticket). The page beside it is the real mockup page in a frame (`board/list.html`,
  `ticket/ticket-working.html`), so D has no menu of its own. That mockup page loses its rows under 1100 px, so
  `draft.js` shows it a little smaller on a small screen (`fit()`); the product page would simply be narrower.

The same in every draft (round 2): ORCH-612 has three steps; Undo takes the ticket back and shows only until the
helper finished the first step, then only Stop ("Ticket taken back, the helper stopped."); a waiting ticket says
"Next"; "Helper ▾" in the chat header picks Helper, Writer or Data helper; a chip in the list is hidden when it
would repeat the chat's title; Send is dimmed while the box is empty; no Enter hint on a phone; a space or an epic
is always proposed first ("Make space with 4 tickets") and made on the click.

How it is built: tokens and master components only; the new looks are in the one `draft.css`, every rule under
`.d4569`. `draft.js` switches a page's parts by `data-when` (none, ticket, going, needs, answered, space, space2,
epic, epic2, undone, kept, added). After a click the page moves on by itself (ticket: step 1, after 5 s step 2,
in B and E then the question).
For pictures: `?done=1` (after the click), `?done=<state>`, `?as=epic`, `?session=survey` (B, another helper),
`?menu=1` (C, the three dots open), `?closed=1` (D, only the button), `?still=1` (no motion),
`?play=1` (what "Play again" in the draft bar does: plays the screen from the top and presses the main button).

Motion (round 2b), master durations and curves only, nothing over 240 ms except the writing itself:
- your message rises in (`d4569-rise`); three dots, then the answer is written word by word with a soft cursor;
  Send is Stop while it is written; the chat stays pinned to the bottom;
- the card grows in after the words; on "Make ticket and start" it turns into the ticket card (`d4569-morph`, the key
  pops), the result line slides in, the chip in the list gets the master's `row-new`;
- the step count cross-fades and the bar fills; the Needs-you card uses the master's `needs-in` and one `needs-pulse`;
- space rows come one after the other (40 ms); starters lift on hover; Copy says "Copied" for 1.5 s.
- Heights that must be measured (grow, morph) run through the browser's `element.animate` with the token values;
  the rest are keyframes in `draft.css`. With reduce motion (or `?still=1`) everything simply shows.

Things to know:
- The master's `[data-copy]` copies the page link, so a message's Copy button uses `data-say` here.
- The Chat page sheet makes every button and link in a chat 44 px high; link chips are set back to their own height.
- Nothing is saved and no helper answers: a sent message gets one line that says so.
- `scripts/check_style.py` names `draft.css` as a new file until it is on the list in
  `brand/tests/style_allowlist.json` (0 hex colours, 0 style blocks); that list is for the build pull request.
