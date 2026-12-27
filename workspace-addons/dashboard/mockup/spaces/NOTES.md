# Spaces (ORCH-4224, Spaces 3)

The Spaces list (`index.html`), one Space's Work tab with a task opened in place (`space.html`) and its Files tab
(`files.html`), as the dashboard draws them on a seeded workspace. They replace the drafts of ORCH-4202 (the owner
picked D2). The pages link the master kit and the dashboard's own sheets by relative path; open them from a static
server rooted at the repo.

The Chat tab (`chat.html`, ORCH-4227, Spaces 6): two panes side by side, the lead helper's chat with two report
cards and a message the person sent, and its terminal (the click-through workspace's stand-in helper has no live
screen, so the terminal pane says so). The pane split, picker and report card are kit widgets (gallery "Pane split").

Not here yet (later Spaces tickets): the lead helper card and its first plan, "+ Helper", a space-level "Add a file".

## Head and empty states (ORCH-5056, owner picked option A, 23 Dec 2026)
- The head of a Space: the name is the headline (`h1.space-name`), the goal the line under it (`p.space-goal`), at every width.
- A Spaces list with no open space has no dashed card: "New space" on top is the one way to make one.
- An empty plan says "Write the first task above, or make a new ticket in this space."

## Space Review (ORCH-4412, owner picked option A and draft D on ORCH-4410, 17 Dec 2026)
- `space-review.html`: a Space's Review tab, the same review page (list and card) under the same head as every tab
  (since ORCH-4506; first it was folded to one line); the tab carries the Space's number.
- `space.html`: the Work tab without its Needs you list; the head says "3 questions wait for you" (link to the
  Review tab), a waiting ticket's row says "Asks you".
- `review-in-spaces.html`: the main Review with only the questions outside Spaces and the "In Spaces" block under
  the Needs you list (a phone: right under the answers).
- `space-review.js` and `space-review-data.js` draw the cards with the master's review deck; nothing is saved.

## Run now (ORCH-4502, owner picked draft D on 18 Dec 2026)
- `space.html` shows the Work tab with the Run now box filled: two tasks that start right away, one that starts after
  another, one that waits for a free helper ("Run after..." menu per row, x "Take it out of Run now", "Model: Let orch
  pick", Clear and the one Start, "Start 2 now, 2 later"), and under "Waiting" a ticket that was started earlier and
  waits for a free helper (with its x). The rows in the box say "In Run now" in their Who cell and have no tick box;
  other open rows nobody works on have "+ Run now". A click on "+ Run now" only adds a row to the box; Start is the
  one click that sends them. On a phone the box's Start sits in a bar (`.run-now-bar`) above the tab bar.
- The looks are the master kit's (`widgets.css`, "Run now"; gallery entry "Run now"). The draft folder stays on the
  draft branch. The words never say line, queue or slot: "starts right away", "starts after ...", "waits for a free
  helper".


## Files and Links (ORCH-4511, owner picked draft C on ORCH-4511, 18 Dec 2026)
- `files.html` and `links.html`: the Files tab and the new Links tab as the dashboard draws them (captured from the real
  page on a seeded workspace): count and search, newest first under Today / Yesterday / This week / Earlier, a click on
  a column head orders by it ("Sorted by … · Back to newest first"), a phone has a Sort menu; Links: every link of the
  space's tickets (on a ticket, evidence of a step, in a note), one row per address with "also on"; Copy link per row.
  Space notes fold to one line with their first words. The drafts A, B and C of that round are deleted.

## One head and gliding tabs (ORCH-4506, owner picked draft A "Glide" of three, 25 Dec 2026)
- Work, Review, Files, Links and Chat have the same head; the head and the tabs do not move on a switch.
- The line under the picked tab slides to the new one (`--dur-slow`), the old page leaves (`--dur-fast`) and the new one
  comes from the side of the tab order, 24 px (`--dur-base`, 50 ms later). Kit: `.tabs.glide`, `orch.tabsFrom`,
  `orch.tabsGlide`. Far down a page the new tab starts at its top. The mockup pages are separate files, so the motion
  itself shows in the dashboard and in the gallery.
- After a click of the person: rows glide to their place, a new one comes in from the left, a removed one leaves to the
  right, an opened row's panel comes in. A routine refresh moves nothing. Reduced motion: everything at once.
- `--s5` from head to tabs to page, `--s4` between the blocks of a page. Files and Links: count, words and search in one line.

## ORCH-4802
- `index.html?spaces=none`: no Space yet is one empty page with one New space; the dashed card comes once a Space exists.
