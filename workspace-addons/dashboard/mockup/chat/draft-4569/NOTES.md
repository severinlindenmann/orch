# ORCH-4569: Chat with your helpers like ChatGPT (four drafts, nothing picked yet)

Owner's words (19 Dec 2026): "add a chat function like any other provider has in web like chatgpt etc.. a similar
interface. maybe combined with live, make me some visuell drafts, the idea is a user can easly direcltx chat with his
agents, and always also has the option to create a space / ticket from it or epics from it, but the user maybe jsut
comes and ask some simple things, or some stuff maybe dont even need to be a ticket, it must be really intiutivie easy
to use clear ux ui, recherche web about best practices, it must be so easy everone can use it"

Start at `index.html`. Each draft has the same four screens: `x-start.html` (empty chat with starters),
`x-quick.html` (a quick question, no ticket), `x-ticket.html` (a chat becomes a ticket in one click),
`x-space.html` (bigger work becomes a space with tickets, or one epic with sub-tickets).

- **A · Ask anything**: one big box in the middle, your chats by day on the left (a chat that became a ticket carries
  its key), under every answer the same three quiet buttons: Copy, Make a ticket, Add to a space.
- **B · Chat and Live together**: the chat on the left, Live on the right. Work is laid out and then runs in the right
  panel (Working, Step 2 of 4, Needs you); the other helpers are chips in the same panel. On a phone: Chat / Live
  tabs and one line above the message box that says what runs.
- **C · orch suggests, you decide**: today's Chat page; orch puts one card into the chat when it turns into work
  (Make ticket, Make a space, Keep chatting); every message has three dots with "Make a ticket from this".
- **D · Chat on every page**: a Chat button at the bottom right opens a slim chat over the page you are on; the helper
  sees that page (Tickets: three tickets into one space; a ticket: answers about it, new work becomes a linked
  ticket). The page underneath is the real mockup page in a frame, so D has no menu of its own.

How it is built: tokens and master components only; the new looks are in the one `draft.css`, every rule under
`.d4569`. `draft.js` switches a page's parts by `data-when` (none, ticket, space, epic, kept; B also needs, answered).
For pictures: `?done=1` (after the click), `?done=epic|needs|kept`, `?view=live` (B on a phone), `?session=survey`
(B, another helper), `?menu=1` (C, the three dots open), `?closed=1` (D, only the button).

Things to know:
- The master's `[data-copy]` copies the page link, so a message's Copy button uses `data-say` here.
- The Chat page sheet makes every button and link in a chat 44 px high; link chips are set back to their own height.
- Nothing is saved and no helper answers: a sent message gets one line that says so.
