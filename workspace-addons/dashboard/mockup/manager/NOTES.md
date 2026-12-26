# Manager (ORCH-4697)

`manager.html`: the Manager page. The owner picked draft A on ORCH-4685. It draws with the dashboard's own
`src/orch_dashboard/web/pages/manager.js` on the demo data in `manager-demo.js`, so page and mockup cannot differ. Looks
come only from the master (`.may-*` and `.mgr-*` in `widgets.css`, gallery "Manager"). Open it from a static server
rooted at the repo.

- States: `?state=off`, `stopped`, `paused`, `no-ai` (no limit set), `full` (the limit is reached), `empty` (nothing needs
  you, nothing done), `loading`, `error`; tabs: `?tab=did`, `?tab=cost`. Clicks change the demo data only.
- A task that only tells (Questions that wait) offers Off and Tells me, nothing it could not do.
- The jobs without AI (ORCH-4698) are rows like any other: Servers and checks offers Off and Tells me, Daily summary no
  Asks first (its card is a question already).
- The roles that ran before the Manager (ORCH-4699) are rows with Off and Alone only: their one switch. The row says when
  the role ran last and what is on in Settings; "Set all to" leaves it, and it has no Look now and no cost line.
- The release keeper has a row only where it is set up, and nothing to set: it runs by its own repeat, as before.
- Not here, although draft A drew it: "Add a task" and "You said yes 18 of 18 times". They are a later ticket (own tasks,
  starting sets and earned permission).
- The short report on Home is in `../home/home.html` (card "Manager", only while it is on).
