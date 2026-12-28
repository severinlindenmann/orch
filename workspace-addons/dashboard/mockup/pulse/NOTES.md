# Pulse (ORCH-4232)

- `pulse.html`: the Pulse page as the product draws it (`pages/pulse.js`), the owner's pick C2 from ORCH-3984 with
  C3's one sentence on top: the since-you-left line (a link to Review while something waits; ORCH-4802 took the
  Needs you card out, Home and Review have it), the filter chips with counts, Last 15 / 60 min / 3 h, Pause,
  one trace per ticket with All helpers first (a spike per helper step, a dot per file written, the thin line under it
  the state of the ticket over time, an amber ring where it needs you) and the quiet tickets folded into one row.
- Made from the running dashboard on sample data (the seeded throwaway workspace of the click-through `g-pulse.cjs`,
  with the workspace stream of ORCH-4231), scripts removed.
- Not in the static page (they need clicks or time): a ticket's lines opened (the click-through takes the picture
  `pulse-lines`), Paused with "Go on · 1 new", Files picked, Last 15 min, the quiet tickets unfolded, the beating dot.
- States the page has: loading (the kit's skeleton card), "Not live" (`UI.pageNotice` with Try again), "All quiet"
  (`UI.pageEmpty`) when nothing happened in 3 h and nothing waits.
- The parts the page is made of are in the master kit: `UI.pulseTrace`, `UI.pulseLegend`, `UI.actRow`, `.chip-row`,
  `.since-line` (gallery "Pulse").
- Who works comes from the same record as Live (ORCH-6585): a helper that sits still is "Idle" at once (a plain pill, no beat) and
  All helpers says "Nobody is working, 1 is idle" (or "1 helper working, 1 idle", "No helper is working").
