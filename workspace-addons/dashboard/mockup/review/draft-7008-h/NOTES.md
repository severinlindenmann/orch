# Draft H: one chat, every review card, and bigger (ORCH-7008, round 3)

One clickable draft for the owner. Nothing here is product code. Start at `index.html`.

| Page | What it is |
| --- | --- |
| `h.html` | The draft: the list with Your helper first, the chat, and a card made bigger at the right or over the whole screen. |
| `cards.html` | Every kind of card on one sheet: as it is in the chat, bigger, and answered. A click opens that state in `h.html`. |
| `index.html` | The overview with three pictures and what to try. |

## Kept from round 2 (draft E)
- The shell: one menu entry "Chat" with the count, the list at the left with "Your helper" as its first row, the chat in the
  middle. Up to 1600 px wide the menu is closed to its icons. On a phone it opens on the list.
- The message box is always on screen. Writing is talk, an answer or a change; words never press a real act.
- After an answer you stay. One line says what happened, with Undo, how many are left and "Next: <name>". Nothing moves by itself.
- A real act has its own surface, the act in the button, and one plain step after it.
- Every chat has its own address (`#choice`, `#main`), and the browser's Back works.
- An epic or space chat: the lead, its tickets with their state, and a ticket's question answered there once.

## New in H
- **One frame for every card**: a top line (the kind, what it holds up, a time), one sentence, the thing, its answers.
  Answered, it folds to one line with Change or Open again. A card the work has passed says "a newer one is below".
- **Four families** (`draft.js`: `KIND`, `K`): Decide (the answers are the card), Look (Done and Later quiet, writing goes on),
  Only you (own surface, one step, Take it back says what it does), Needs you (no card: the helper talks, or a list you tick).
- **Three sizes**: in the chat; Beside, with a line you can pull by mouse or arrow keys (one width is kept); Whole screen, which
  keeps the answers, the box and the helper's last line (a click unfolds the chat). Esc steps down one size and the focus goes
  back to where it came from. The thing grows from its place and back (240 ms, master tokens; none with reduced motion).
  A phone has the chat and Whole screen only. When Beside does not fit beside a 480 px chat, the list narrows first; when that
  is not enough, Bigger opens Whole screen.
- **Point at it**: in both big sizes a click on a part (a spot in a picture, a passage, a row, a tile) puts "About: <part>" in
  the box. Several can be collected and sent as one message. The part then shows what is new.
- **One filled button**: the suggested answer of an open question. While you write, Send is the filled one.
- **One sign**: an amber dot means your turn, a ring means a helper works, nothing means quiet. Checks are grey.
- **Your helper holds what is not one card**: one question from 4 tickets (one answer, or one by one), 6 small finished things
  (Close all 6 / Look through, with Undo), a set of 5 walked in place. One line lands in each ticket's own chat.
- **Two open cards in one chat**: the newest stands open, the older one is a line with its question that opens in place.
- **Volume**: the small draft bar switches between 7 and 41 that wait. With 41 the list shows the first 8 that hold up work and
  the first 4 to look at, "10 more" opens the rest, Working and Quiet fold.
- **A long chat** opens at "New since yesterday 18:10"; older lines load above as you scroll up, and what you read stays put.
- **A table of 400 rows** is drawn in windows: only the rows in sight are in the page.

## A state by address (for pictures)
`h.html?s=<kind>`, `<kind>-beside`, `<kind>-whole`, `<kind>-done`, with kind one of
`question choice ideas beforeafter pictures document result words numbers tests live run try blocked`; and
`volume long helper batch set end epic space point changed`, plus `two` (two open cards, an out-of-date card, the Reviewer's
line) and `timed` (a card with a time). `?v=41` is the long list. On a phone `-beside` is Whole screen.

## What is pretend
- No helper runs. How it takes your words is a handful of word rules: a question (ends with "?" or starts with why, what,
  how…), an answer by name or place ("the first one", "B, but…"), "done", a real act named in words, "keep 1, 3 and 5",
  "only Zurich", "fix the one that failed". Anything else on a finished thing is a change: two steps, then a new card.
- A change you point at only marks the part with your words; the thing itself is not redrawn. A question about a part gets the
  same answer as a question about the whole card.
- Pictures, the map, the photos and the posters are drawings. The 30 photos and the 400 bookings are generated.
- In the 7 view the other nine kinds are already answered (their chats are under Quiet; Change or Open again opens them).
  The 41 view adds 23 simple tickets so the list is long.
- The menu of a chat's head (Tasks, Files, History, Earlier results) opens, but its entries do nothing.
- "New" makes an empty chat. The working helpers do not move. Nothing is saved: a reload starts over.
- The menu, the top bar and the phone's tab bar are a still picture of the shell.

## Where the draft leaves the concept, and why
1. **Ideas, Before and after, and Changed words are in Decide**, as the binding part of the concept says, although
   `cardkinds.py` has them under "Look at the result" today.
2. **Beside has no title of its own**: the chat next to it has it. Only the kind stands there, with the two size buttons.
3. **A Choice keeps its small pictures in the chat while it is shown Beside**, because they are its answers. A Look card hides
   its small thing while the same thing is large at the right.
4. **Going bigger from an epic's chat moves you into the ticket's chat**, so "About:" belongs to one chat only.
5. **Later on a Put it live card is "Not yet"**: it stays open and goes to the end of the line. Run it has "Leave it off",
   which answers it.
6. **The 7 count is 5 chats and 2 batches in Your helper.** The six small finished things do not count: nothing in them
   needs you. The four tickets behind the one question appear in the list only once it is answered.
7. **Try it yourself and Blocked keep a small top line** (the kind and what it holds up) although they are not cards, so the
   amber dot and the word are in the same place everywhere.
8. **With 41, the first rows of a group are shown, not only a count**, so Next has a visible line to walk.
9. **In Whole screen the chat, unfolded, leaves out the card that is shown large**, so its answers stand once.

## Not done here
- Find in a chat, keys for next and previous, two chats side by side (cut by the challenge).
- Light colours (the master is dark only today). Files and voice in the box.
- When the owner picks: the looks move into the master (`widgets.css` and the gallery) and this folder is deleted.

## Files
- `draft.js`: the demo data, the pretend helper, the card frame and the fourteen kinds, the three sizes, and the sheet.
- `draft.css`: the draft's own looks, every rule under `body.d7008h`, tokens only.
- `h.html`, `cards.html`: the page with an empty body; `draft.js` fills it.
- `shots/`: pictures made with `orch shot`; only the three that `index.html` shows are in git.
