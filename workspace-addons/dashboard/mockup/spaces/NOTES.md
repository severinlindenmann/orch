# Spaces (ORCH-4224, Spaces 3)

The Spaces list (`index.html`), one Space's Work tab with a task opened in place (`space.html`) and its Files tab
(`files.html`), as the dashboard draws them on a seeded workspace. They replace the drafts of ORCH-4202 (the owner
picked D2). The pages link the master kit and the dashboard's own sheets by relative path; open them from a static
server rooted at the repo.

The Chat tab (`chat.html`, ORCH-4227, Spaces 6): two panes side by side, the lead helper's chat with two report
cards and a message the person sent, and its terminal (the click-through workspace's stand-in helper has no live
screen, so the terminal pane says so). The pane split, picker and report card are kit widgets (gallery "Pane split").

Not here yet (later Spaces tickets): the lead helper card and its first plan, "+ Helper", a space-level "Add a file".

## Space Review (ORCH-4412, owner picked option A and draft D on ORCH-4410, 17 Dec 2026)
- `space-review.html`: a Space's Review tab, the same review page (list and card) under the head folded to one line
  (`.space-fold`); the tab carries the Space's number.
- `space.html`: the Work tab without its Needs you list; the head says "3 questions wait for you" (link to the
  Review tab), a waiting ticket's row says "Asks you".
- `review-in-spaces.html`: the main Review with only the questions outside Spaces and the "In Spaces" block under
  the Needs you list (a phone: right under the answers).
- `space-review.js` and `space-review-data.js` draw the cards with the master's review deck; nothing is saved.

## Files and Links (ORCH-4511, owner picked draft C on ORCH-4511, 18 Dec 2026)
- `files.html` and `links.html`: the Files tab and the new Links tab as the dashboard draws them (captured from the real
  page on a seeded workspace): count and search, newest first under Today / Yesterday / This week / Earlier, a click on
  a column head orders by it ("Sorted by … · Back to newest first"), a phone has a Sort menu; Links: every link of the
  space's tickets (on a ticket, evidence of a step, in a note), one row per address with "also on"; Copy link per row.
  Space notes fold to one line with their first words. The drafts A, B and C of that round are deleted.
