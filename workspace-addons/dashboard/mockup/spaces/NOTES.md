# Spaces (ORCH-4224, Spaces 3)

The Spaces list (`index.html`), one Space's Work tab with a task opened in place (`space.html`) and its Files tab
(`files.html`), as the dashboard draws them on a seeded workspace. They replace the drafts of ORCH-4202 (the owner
picked D2). The pages link the master kit and the dashboard's own sheets by relative path; open them from a static
server rooted at the repo.

Not here yet (later Spaces tickets): the lead helper card and its first plan, "+ Helper", the Chat tab, a space-level
"Add a file".

## Space Review (ORCH-4412, owner picked option A and draft D on ORCH-4410, 17 Dec 2026)
- `space-review.html`: a Space's Review tab, the same review page (list and card) under the head folded to one line
  (`.space-fold`); the tab carries the Space's number.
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
