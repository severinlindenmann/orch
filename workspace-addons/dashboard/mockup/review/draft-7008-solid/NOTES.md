# Drafts, round 2: one solid chat (ORCH-7008)

Three clickable drafts for the owner to pick from. Nothing here is product code. Start at `index.html`.

The chat is the same in all three. They differ only in what brings you to the next thing.

| Page | What leads |
| --- | --- |
| `e.html` | The list. One menu entry "Chat" with the count; no Review, no Live. The list says who waits, who works and why. |
| `f.html` | The page. No Chat, Review or Live entry. Every page is its chat; a slim bar below says "Your turn · 5 of 7" with Back, Next, who works now and All. |
| `g.html` | Your helper. Home is the chat with your main helper. It hands you one card at a time, each with its own answers and "Write about this". |

## The one chat part (draft.js: `chatPart` and `panel`)
- The head says the state in words and a shape: "Your turn · stopped until you answer", "Your turn · finished, have a look",
  "Working · step 3 of 5" with Stop, "Stopped: the provider's page did not open", "Quiet", "Done".
- Live work is the last line of the chat. It opens in place to its steps; Watch puts the helper's screen in the panel.
  When it ends it folds to "Worked 4 s · 4 steps" and the result line stands under it.
- The result lives in the panel at the right (Result, Tasks, Files, History; an epic or space opens on Tickets).
  In the chat it is one card line, "Result 2 · Trip page with a hotel · Show". On a phone Show opens the panel as a full sheet.
  "You asked for / You got" is inside the result. Earlier results are one click away. "Undo this change" stands under the newest.
- A question stands above the box with its answers. Pictures of the choices are on top of the panel. Answered, it is one line,
  "You chose Layout A · Change". Asking back keeps it open.
- No switch in the box. The helper's first line says how it took your words: "Only an answer, nothing changed.",
  "Changing it. Result 2 comes · Stop", or "Nothing started."
- Written while it works: "Waits for the helper to read it", then "Read".
- Later and Done stand beside the head when it is your turn. Both have Undo. Writing in a done one opens it again.
- After an answer, Done or Later you stay where you are. "Next: <name>" is offered and never moves by itself.
- What finishes while you are somewhere else waits under "1 new". The order of the list is frozen until you press it.

## The demo data (one block at the top of draft.js)
30 conversations: 7 wait (4 stopped until you answer, 3 finished), 8 working, 1 stopped by a problem, 14 quiet or done.
2 spaces (Shop move, Spring sale), 2 epics (New Home page with 6 tickets, Spring newsletter with 3), loose tickets,
2 chats without a ticket. By hand: the trip ticket PIL-21, the epic PIL-40, the space Shop move, the done ticket PIL-12.

## A state by address (for pictures)
`?s=start | asked | working | watch | result2 | epic | answered | space | done | all | new`.
`working` stands still so a picture shows the same step every time. `all` is F's sheet, E's list on a phone, and in G the
helper's list of what waits.

## What is pretend
- No helper runs. The trip has its own answers ("night ferry", "hotel", "cheaper"); every other text gets a plain
  answer (a question) or a plain "Changed" result (anything else). Question or change is told by simple rules.
- The helper's screen under Watch is a drawing, not a real screen.
- The working helpers move one step every six seconds and never finish, except Price tags for the window: it finishes
  eight seconds after your first message, so "1 new" can be seen.
- In an epic or space the lead names a ticket by a word in your message.
- In G the main helper finds a ticket by a word of its name, and knows a few questions (working, quiet, what holds up).
- Nothing is saved: a reload starts over. The menu, the top bar and the phone's tab bar are a still picture of the shell.
- "New chat" (E) makes an empty chat; New ticket does nothing.

## Where the drafts leave the concept, and why
1. **The place is a small line on each row, not the first grouping.** The concept says "the list by space and epic". With
   30 conversations, grouping by space first hides what waits; the list groups by turn and each row names its epic or space
   above the title. The quiet ones, opened, are grouped by space and epic.
2. **A question is counted once, at the ticket that asks.** The epic shows its ticket's question above its own box, but
   the list and the count have one row for it (Build the layout), not two. The epic's own light is derived: "Your turn ·
   one ticket has a question".
3. **A problem is a question.** "Stopped by a problem" uses the same place above the box, in red, with "Try again" and
   "Leave it for now". No extra pattern.
4. **A real act is a button with its number in it** ("Send to 412 customers"). Writing "yes, send it" gets "I do not send
   on words alone." It has no Change afterwards, because it cannot be taken back.
5. **Two Stops while a change runs** (head, and the helper's first line). The concept names both; the one in the head is
   the one that is always there.
6. **Later and Done only where they mean something.** Later shows when it is your turn; while a helper works the head has
   Stop instead of Done.
7. **A row that changed stays where it is** and says what happened ("You chose Layout A · working", "Done", "Later").
   Only "1 new" sorts the list again. The counts change at once.
8. **On a phone the head has a "Result" (or "Tickets") button**, because the result line may have scrolled away and the
   panel is not in sight.
9. **"1 new" in a chat on a phone** sits on the way back ("Chat · 1 new", "Your helper · 1 new"), since the list is not
   in sight there.
10. **A ticket inside a space shows as a line in the lead's chat** with the same light (Keys from the landlord), so live
    work is seen without opening the panel.
11. **G hands the next card only when you press Next.** The concept says "one thing at a time"; rule 9 (nothing moves
    under your hands) wins. Earlier cards fold to one line with Open.
12. **G can show lists when asked** ("8 working", "All 7 that wait"), so nothing is out of reach. They are lines to open,
    not more cards.
13. **A chat without a ticket has no panel** until it has a result.
14. **Stopped work offers "Go on"**, so Stop is not a dead end.

## Not done here
- Two chats side by side (named on the card as "later").
- Light colours: the master is dark only today.
- Files and voice in the box.
- When the owner picks: the chosen looks move into the master (`widgets.css` and the gallery) and this folder and
  `draft-7008/` are deleted.

## Files
- `draft.js`: the demo data, the pretend helper, the one chat part, and the three ways to the next thing.
- `draft.css`: the drafts' own looks, every rule under `body.d7008s`, tokens only.
- `e.html`, `f.html`, `g.html`: the shell with an empty page body; `draft.js` fills it. Only the menu differs.
- `shots/`: pictures made with `orch shot`; only the three that `index.html` shows are in git.
