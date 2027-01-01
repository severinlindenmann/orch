# Inbox (ORCH-4002)

- `inbox.html`: the Inbox page as the product draws it, in look B (the owner picked it on ORCH-6223, 26 Dec): one list
  in groups. The Gatekeeper (its switch and what it blocked: Let it through, Delete), Needs your click, With a space,
  Came in (per space: where each item went, Undo, Suggest, Sort or Sort and start (ORCH-6224)). A row has one main button and "Somewhere else"
  (spaces and tickets with one search, Make ticket and start, New ticket, Forward, Delete). After a give to a space the
  row offers "Always for this sender"; Settings › Inbox lists those with Remove. A mail that says which of your addresses
  it came to (ORCH-7007) is offered by that address ("Always for this address", "Only from this sender"), and Settings ›
  Inbox has "Your mail addresses" with a picker per address. The click-through `g-inbox-spaces.cjs`
  takes the pictures of the open menu, the offer and the Gatekeeper switched off.
- Put on tickets and Bin keep the drop cards of look M (ORCH-3997). The notes below that name "Other ticket", the "…"
  menu or a Forward button on the card are from before look B: they are in "Somewhere else" now.
- Made from the running dashboard on sample data (a seeded throwaway workspace), scripts removed. The pictures are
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
- ORCH-6720: the item window shows a text file's words (told by its content, so also with no type in its name);
  a PDF opens in it and a recording gets a player
  (`inbox-pdf`, `inbox-voice`); any other file that is not a picture says "There is no preview for this kind of file." and offers the download. A file
  without a type gets one from its content when it goes on a ticket (answer → answer.txt). `g-inbox.cjs` takes
  `inbox-text-preview` and `inbox-no-preview`.
