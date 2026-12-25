# Space tabs: one head on every tab, smooth switch (ORCH-4506)

Three clickable drafts, no product code. Open `index.html`: its tab buttons switch all three at once. The owner picks one
on the ticket's card; after the build the folder goes.

The same in all three: Work, Review, Files, Links and Chat share today's full head (name, goal, facts, progress, Add a
task); this takes back the one-line head on Review (`.space-fold`, ORCH-4412). Head and tabs do not move on a switch, a
switch far down the page starts the new tab at its top, Review is as wide as the other tabs, Files and Links have one
line with count, words and search. Old page out in `--dur-fast`, new page in after 50 ms in `--dur-base`. A leaving card
goes first, then the rest moves up. Reduced motion: everything at once.

| | A Glide | B Settle | C Lift |
|---|---|---|---|
| Tabs | the line slides, `--dur-slow` | the line fades over, `--dur-base` | a highlight moves, `--dur-slow` |
| Page | slides 24 px with the tab order | 4 px rise, rows 15 ms apart | on one card, its height follows |
| Scrolled down | tabs stay on top (as today) | name, tabs and progress in one bar | tabs stay on top |
| Numbers | change at once | roll in the head and the tab | swell once |
| A file | from the side | rises in the middle | grows from its row |
| Head to tabs, tabs to page | `--s5`, `--s5` | `--s4`, `--s4` | `--s5`, `--s3` |

What the build changes in the motion contract (`DESIGN.md`): "Tab switch 0 ms" in all three; B also "no stagger" and
"numbers never animate"; C also numbers, and adds a new tab look to the kit.

Challenged by an outside reviewer on 25 Dec 2026. Fixed: an empty page after a fast switch back, old and new page readable
at once, a half-folded head in B, a double title and squashed file in C, Review narrower than the other tabs.
Left as they are: the owner's own goal text, the words Epic and PER-30 (today's product), no undo for an answer (not motion).
