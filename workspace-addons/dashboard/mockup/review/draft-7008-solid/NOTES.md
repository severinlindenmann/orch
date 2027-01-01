# Drafts, round 2: one solid chat (ORCH-7008)

Three clickable drafts for the owner to pick from. Nothing here is product code. Start at `index.html`.

The chat is the same in all three. They differ only in what brings you to the next thing.

| Page | What leads |
| --- | --- |
| `e.html` | Everything in one place. One menu entry "Chat" with the count; no Review, no Live. The list leads: its first row is the chat with your helper, under it every conversation says why it waits or what it does right now. |
| `f.html` | The page. No Chat, Review or Live entry. Every page is its chat; a slim bar below has the count, Back, Next with the name, "8 working" and All. |
| `g.html` | Your helper. Home is the chat with your main helper. It hands you one card at a time, each with its own answers and "Write about this". |

## The one chat part (draft.js: `chatPart`, `homePart` and `panel`)
- **The head** says the state in words and a shape: "Your turn · stopped until you answer" (filled diamond), "Your turn ·
  finished, have a look" (hollow diamond), "Working · step 3 of 5", "Stopped: …", "Quiet", "Done". It holds Stop while a
  helper works (on a phone Stop is on the live block instead: never two on one screen).
- **The result in the chat is the review card**: small picture, title, one line, up to three "You got" checks, what is
  new, Open, and Later and Done ON the card, nowhere else. Older results fold to one line. When the panel at the right
  already shows that result, the card is short and says "Shown at the right". "Undo this change" is on the newest card.
- **The panel at the right** shows the result large (Result, Tasks, Files, History; an epic or space opens on Tickets).
  When it does not fit beside a 480 px chat it is a sheet that Open brings (a phone: the whole screen).
- **Live is the last block of the chat**: the steps and a small live picture of the helper's screen. A click makes it
  large: in the panel, and on a phone in place, so the message box stays below.
- **A question stands above the box** with its answers, and stays until it is answered or taken back by name ("Skip this
  question"). Anything else written is talk and gets a real answer about the question; nothing starts. When the panel is
  not in sight, the pictures of the choices are the buttons themselves. Answered, it is one line with "Change".
- **A real act** (send) is its own block with an icon: the act and its number in the button ("Send to 412 customers"),
  then one plain step in place, "Send now" / "Not yet". Afterwards "Sent to 412 customers · 18:06", no Change. A wish in
  words asks again with the new number. "send it to Tom" in a sentence is named ("I don't send by myself. Here is the
  button.") and becomes such a button.
- **Work starts only on a clear change** (a verb that changes something, and what). Unclear words get an answer plus ONE
  button that names the change. "never mind" while it works offers Stop. "go on" continues only what was stopped.
  Words against an answer already given ask back with the button ("You chose 5 to 20 GB. Change it to more than 20 GB?").
- **Written while it works**: "Waits for the helper to read it", then "Read". After Stop: "Not read · Send again".
- **After an answer, Done or Later** you stay. One line says what happened, with Undo, "5 left" and "Next: <name>".
  At the end: "That was all that waits. 8 are working, I tell you when one is ready."
- **Counts**: "7 wait for you" everywhere; once you started going through, "5 left".
- **Every chat has its own address** (`#PIL-21`, `#Shop-move`, `#helper`), the browser's Back works, and after going up
  from a ticket to its epic there is "Back to <ticket>".
- **Nothing moves under your hands**: a row that changed keeps its place and says "Now working · …"; a heading counts
  what is still so ("all answered" at the end); "1 new" or "Put in order" sorts the list when you press it.

## Only in E
- First row of the list, always: "Your helper · 4 hold up work". Its chat is G's Home: the card in hand, "what should I
  do first?".
- Up to 1600 px wide the menu is closed to its icons, so the list gets 320 px and titles are readable.
- "7 wait for you" and "8 working" on top of the list are buttons that jump to that group.
- On a phone it opens on the list. Inside a chat the tab bar steps away and "7 wait for you · Next: <name>" stands above
  the box. Coming back keeps the list's place.

## Only in G
- One box at a time: while a card's own box is open the main box is one quiet line, "Ask your helper something else".
- "Why is this not finished?" and "what would you do?" in the main box are answered about the card in hand.
- A card you had in hand folds to one line ("Build the layout · you chose Layout A · working").

## The demo data (one block at the top of draft.js)
30 conversations: 7 wait (4 stopped until you answer, 3 finished), 8 working, 1 stopped by a problem, 14 quiet or done.
2 spaces (Shop move, Spring sale), 2 epics (New Home page with 6 tickets, Spring newsletter with 3), loose tickets,
2 chats without a ticket. By hand: the trip ticket PIL-21, the epic PIL-40, the space Shop move, the done ticket PIL-12.

## A state by address (for pictures)
`?s=start | asked | working | watch | result2 | epic | answered | space | act | done | end | all | new`, and for E `helper`.
`working` stands still so a picture shows the same step every time. `all` is F's sheet, E's list on a phone, and in G the
helper's list of what waits. `end` is after all seven.

## What is pretend
- No helper runs. How the helper takes your words is a handful of word rules (question, clear change, never mind, go on,
  no, a send, a place after "only … in"). The trip has its own answers; any other clear change gives a plain "Changed"
  result with your words in it.
- The helper's screen is a drawing, not a real screen.
- The working helpers move one step every six seconds and never finish, except Price tags for the window: it finishes
  eight seconds after your first message, so "1 new" can be seen.
- "38 customers in Zurich" is the same number for every place you name.
- In an epic or space the lead names a ticket by a word in your message. The main helper finds a ticket by a word of its
  name and knows a few questions (first, working, quiet, what holds up).
- Nothing is saved: a reload starts over. The menu, the top bar and the phone's tab bar are a still picture of the shell.
- "New chat" (E) makes an empty chat; New ticket does nothing.

## Where the drafts leave the concept, and why
1. **The place is a small line on each row, not the first grouping.** With 30 conversations, grouping by space first
   hides what waits; the list groups by turn, each row names its epic or space. The quiet ones, opened, are by space.
2. **A question is counted once, at the ticket that asks.** The epic shows its ticket's question above its own box, but
   the list and the count have one row for it. A ticket's problem stays at the ticket and shows in the space as a line.
3. **A problem is not an answer.** Same place above the box, in red, "Try again" says "Trying again" and works; it does
   not count as answered.
4. **The result card is short when the panel shows the same result.** Otherwise the same thing stands twice side by
   side. Later and Done stay on the short card too.
5. **Later stands on the question when there is no result yet** (Build the layout), because there is no card to carry it.
   A conversation with no result and no question has no Done; it needs none.
6. **A row that changed stays where it is** and says "Now working · …". "Put in order" appears on top of the list; it is
   the same click as "1 new".
7. **A button the helper offers belongs to its newest words.** Once you write again it is gone, so there is only one.
8. **A send inside a longer sentence**: the send becomes a button, the rest ("make it blue") is taken as usual.
9. **G hands the next card only when you press Next**, and G can show lists when asked ("8 working").
10. **A chat without a ticket has no panel** until it has a result.
11. **On a phone the live block's Stop is on its own line** under the words, so it is never cut.

## Not done here
- Two chats side by side (named on the overview as "later").
- Light colours: the master is dark only today.
- Files and voice in the box.
- When the owner picks: the chosen looks move into the master (`widgets.css` and the gallery) and this folder and
  `draft-7008/` are deleted.

## Files
- `draft.js`: the demo data, the pretend helper, the one chat part, and the three ways to the next thing.
- `draft.css`: the drafts' own looks, every rule under `body.d7008s`, tokens only.
- `e.html`, `f.html`, `g.html`: the shell with an empty page body; `draft.js` fills it. Only the menu differs.
- `shots/`: pictures made with `orch shot`; only the three that `index.html` shows are in git.
