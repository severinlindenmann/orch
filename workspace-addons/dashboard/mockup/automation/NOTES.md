- Aligned shell counts, helper naming, headers and shared preview controls.
- Shared snapshot: 3 need you; Anna and Ben own tickets; Helper is the helper. Newsletter 23 min; survey 12:26; sign 12:32; typo 12:27; question 27 min.
- Motion: retain entry, progress and status transitions; honor reduced motion. Preview stays collapsed until requested.
- Performance target: no new dependencies or external network requests; interactions below 100 ms and animation frames below 16.7 ms. Loading and empty states remain available through the Preview pill.

## Revised after the owner's comment (13 Nov)

- automation-edit.html: How often now has one full row of choices: Every day, Every week, Every month and Custom, with Every week selected initially.
- automation-edit.html: Only relevant fields appear below, with labels on the left, selectable weekday chips, a compact day-of-month select and a matching time field.
- automation-edit.html: A live plain summary starts with “Runs every Monday at 08:00”; Custom allows a chosen number of days between runs, and shorter months explain when the last day is used.
- automation-edit.html: Checked all four choices, multiple weekdays, loading, empty and the shared Preview pill at 1280 and 1920 px; kept the shared shell, demo ticket data and motion.


## Revised after the owner's comment (13 Nov)

### automation-edit.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### automation.html

- Reviewed the page for disclosure links and crowded text; the existing plain sections and shared layout remain in place.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### automation-edit.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### automation.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.

- Save repeat (e2e 15 Nov): the window closes at once; the list shows the repeat as "<ticket> · Saving…" until it is stored (try Save in automation-edit.html).
- Bug hunt 17 Nov (ORCH-231): the ticket picker shows the ticket number and "· already repeats"; choosing such a ticket shows "This ticket already repeats … Saving replaces that plan." and Save reads "Replace repeat". Editing a repeat: Delete repeat sits at the left, apart from Save, and asks first in the window ("Delete this repeat? … Keep it / Delete repeat"). Save and Delete close the window at once; the ticket's own row shows "<number> · <title> · Saving…" with the new plan, or "· Removing…", until the list has the change.

## Repeating and Once in two compact tables (ORCH-537, 18 Nov)

- automation.html: the one table is split into "Repeating" (plan, next time, last time, switch) and "Once" (ticket, starts, Start now); one-time rows lose the "Once" / "Not yet" / "One-time wake-up" words they repeated.
- Both tables use the compact table rows (40 px, the quiet line beside the name); a table shows five rows and the rest behind "Show N more".
- Second round (owner: "make all look a bit tighter and compact and nicer", challenged with an outside review): Coming up is the compact week (frequent repeats as one line of pills, one row per day with its starts on single lines, empty days folded into one row); Recent starts is a compact one-line table; long ticket names end with "…" on one line (full name on hover); at phone width a compact table row is the name, one quiet line of facts, then the buttons.

## Time zone beside the time (ORCH-1861, 24 Nov)

- automation-edit.html: the Time field names the zone it is read in beside it ("Europe/Zurich"), on one line at phone width too. In the product the name comes from the automation add-on, never from the browser: a new repeat shows the zone `orch automation repeat` saves without `--tz`; a saved one its own, an old one saved without a zone "UTC" (as the scheduler reads it).
- `?mode=edit&zone=utc`: an old repeat read in UTC. Saving keeps a repeat's own zone (ORCH-1969), so the window no longer warns that saving moves it.
- automation.html list: the product's Next time now ends with the zone of this computer ("Mon 30 Nov, 08:00 CET").

## Save keeps the zone; calendar and notice name it (ORCH-1969, 25 Nov)

- Save in the repeat window keeps the repeat's own saved zone (the automation add-on reads it when the dashboard saves a plan); a new repeat takes the default. With "New repeat" on a ticket that already repeats, the zone beside the time is that repeat's own.
- automation.html: the Coming up heading names the zone of its times ("13–19 November · CET"; both names in a week that crosses summer time, "CEST / CET"), the status line says "Next: Monday at 08:00 CET", and Once "Starts" ends with the zone like Next time. The zone is always named: the add-on cannot know where the viewer sits.

## Polish (ORCH-2097, 25 Nov)

- automation.html follows the product's block order: Coming up, then Repeating and Once, then Recent starts; the "Compact rows" toggle the product never had is gone.
- Recent starts has no "Latest activity" line (it repeated the title); its empty text names the next start in plain words, by title, never the ticket number: "<title> starts Monday at 08:00. Use Start now to run one sooner." While automation is stopped it names no time.
- Empty page (`?state=empty`): the same word as the loaded table, "Repeating" above its card, "No repeats yet"; the one button is New repeat in the page header.
- Footnote: "Incoming from your phone and other workspaces · On / Off / Can't connect just now, trying again", never "relay" or "listening".
- Dates in the tables have no leading zero ("Tue 1 Dec"), as the week strip writes them.
- Product fix behind it: the dashboard no longer swaps every icon in an add-on page for an "open in new tab" arrow (the empty states showed it).

## Relay off: no incoming footnote (ORCH-2022, 25 Nov)

- automation.html: the footnote "Incoming from your phone and other workspaces · … / Manage incoming work →" is the relay-on demo. `?relay=off` shows the page of a workspace without the relay: no footnote, no link, no phone or relay words (R1.1). The product does the same (`orch automation view` and `status` read `orch addon list`).

## W-051 (owner 28 Nov): repeats beside the panel

- automation.html: in a page area under 900 px (beside the right panel at 40 %, or a 1024 / 768 window) each repeat and
  each one-time start is a two-line row: the name, then the plan, the next and the last time on one quiet line ("Last
  time" is last, so it is what "…" drops first), with Start now, Edit and the switch always in view at the right.
- A wide page keeps the table; a phone-width window (up to 720 px) keeps the table's card form.
- See it: narrow the window under 900 px, or open `automation.html?room=617` and `?room=785` (the page area of a 1440
  window with the panel at 40 %, menu open and closed). The form is drawn by `narrow-rows.js` from the same rows.
- ORCH-6918 (31 Dec, owner): New repeat opens with "Choose a ticket" and no ticket chosen; Save repeat and Start now wait until one is chosen. Opened from a ticket, that ticket is there at once.

## Not the owner (ORCH-6915, owner's yes 31 Dec)

- `automation.html?person=other`: every button is grey, and one line under the heading says why, also on a phone: "Only the owner can change this page. Ask the owner." The owner never sees the line.
