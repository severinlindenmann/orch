# Inbox (ORCH-4002)

- `inbox.html`: the Inbox page as the product draws it, in the owner's look M (picked on ORCH-3997): drop cards with
  big tiles, the proposal line (ticket, how sure, one-line reason), one main button that names the ticket, Other ticket
  and New ticket, Delete in the "…" menu with Undo, the slim "N put by themselves today · See · Undo" strip.
- Made from the running dashboard on sample data (a seeded throwaway workspace), scripts removed. The four pictures are
  drawn samples, not photos.
- Not in the static page (they need clicks): the picked state ("2 of 3 selected", the bar), the item window with
  time, place and camera, the Bin view. The click-through `g-inbox.cjs` takes their pictures.
- The Chat page's "Where does this go?" card links here (`../chat/chat.html`). Settings: `../settings/settings-inbox.html`.
