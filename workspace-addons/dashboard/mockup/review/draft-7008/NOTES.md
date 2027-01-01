# Drafts: Review inside the chat (ORCH-7008)

Four clickable drafts for the owner to pick from. Nothing here is product code. Start at `index.html`.

| Page | The idea |
| --- | --- |
| `a.html` | Chat with the card in it: Review keeps its list of what waits; the result is the helper's newest chat message. |
| `b.html` | Point at the result: the result fills the page, every part can be clicked and written about. |
| `c.html` | One running conversation: one stream, each result with its replies and its own box. |
| `d.html` | Your turn / their turn: no Review page; the ticket, epic or space page is the chat with the result pinned. |

## What every draft shares (from the concept)
- One message box, always on screen. A switch in it says what Send does: "Just ask" or "Change it". orch guesses
  from the words; a click on the switch overrules the guess. The line under the box says it in a sentence.
- A question gets an answer and the result stays. A change shows live steps with Stop and Undo, then the new result
  takes the old one's place as "Result 2 · newest"; Result 1 is one click away, with "Use this one again".
- "Thanks" and "ok" never start work.
- An open question stays pinned above the box until it is answered (in D on a wide screen it is in the pinned result
  on top). A click or writing the option's name answers it; the card and the chat change together.
- "Done for now" is a quiet button with Undo. Writing in a closed one opens it again.
- In an epic or a space the line under your message says where it went: "Sent to PIL-41 · Change".

## Files
- `draft.js`: the demo data (one block at the top), the pretend helper, and the four layouts.
- `draft.css`: the draft's own looks, every rule under `body.d7008`, tokens only.
- `a.html` to `d.html`: the frame of the Review mockup page with an empty page body; `draft.js` fills it.
- `shots/`: pictures made with `orch shot`; only the four that `index.html` shows are in git.

## A state by address (for pictures)
`?s=start | asked | working | result2 | epic | answered | space | closed | done`, and `c.html?s=new` for the
"1 new" bar. `working` stands still so a picture shows the same step every time.

## What is pretend
- No helper runs. The answers are fixed sentences; "Add a hotel near the port" and "Is the night ferry cheaper?"
  have their own, every other text gets a plain reply or a plain "Changed" line in a new result.
- Question or change is told by simple rules (a question mark, a first word such as is, can, what, why).
- Where a message goes in an epic or space is picked by a word in it.
- Nothing is saved: a reload starts over. The menu on the left, the top bar and the bar at the bottom are a still
  picture of the real frame.
- "Goes quiet by itself on 8 Jan" (draft D) is a sentence only.

## Not done here
- Light colours: the master is dark only today.
- Files and voice in the box.
- When the owner picks: the chosen looks move into the master (`widgets.css` and the gallery) and this folder is deleted.

## After the second look (pictures, 1 Jan)
What is new and the open question come first in every result. One Stop only. The switch is hidden when there is nothing to choose
(an answer, "Thanks"). B: a mark on every part that can be clicked; on a phone the newest reply stays beside the result.
D: the pinned result folds.
