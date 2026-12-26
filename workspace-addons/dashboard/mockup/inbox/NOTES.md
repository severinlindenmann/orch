# Inbox (ORCH-4002)

- `inbox.html`: the Inbox page as the product draws it, in the owner's look M (picked on ORCH-3997): drop cards with
  big tiles, the proposal line (ticket, how sure, one-line reason), one main button that names the ticket, Other ticket
  and New ticket, Delete in the "…" menu with Undo, the slim "N put by themselves today · See · Undo" strip.
- Made from the running dashboard on sample data (a seeded throwaway workspace), scripts removed. The four pictures are
  drawn samples, not photos.
- Not in the static page (they need clicks): the picked state ("2 of 3 selected", the bar), the item window with
  time, place and camera, the Bin view. The click-through `g-inbox.cjs` takes their pictures.
- The Chat page's "Where does this go?" card links here (`../chat/chat.html`). Settings: `../settings/settings-inbox.html`.
- ORCH-4548 (owner picked A, 18 Dec): the middle tab is "Put on tickets" (was "Put by themselves"): every item put on
  a ticket in the last 7 days, by you or by itself, with its ticket ("Put there by you" / "Put there by itself").
  The click-through `g-inbox.cjs` takes its picture (`inbox-put-on-tickets`).
- ORCH-4802: `inbox.html?inbox=none`: nothing waiting, put or binned is one empty state with Choose files; tabs, search and hint come with the first item.
- ORCH-4702 (owner picked F, 22 Dec): "Make ticket and start" is the main button of a drop with no ticket proposed and
  the last button of a drop with one; "New ticket" (made, not started) moved into the "…" menu.
- ORCH-6211: with the relay on, Forward sits beside Other ticket (a window: workspaces, why, more to send, delete here
  after). A proposed workspace gives "Send to Kitchen", one click (owner, 26 Dec: nothing goes by itself). The window
  is not in the static page: the click-through `g-inbox-forward.cjs` takes its pictures.
